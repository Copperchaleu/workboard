import type { Stage } from './types';

export type GanttRange = 'three' | 'six' | 'all';

interface StageObservation {date: string; stage: Stage | null; added_order: number | null}
export interface GanttActivity extends StageObservation {id: string; label: string}

export interface GanttItem {
  project_id: number;
  first_activity_date: string | null;
  stage_changes: (StageObservation & {from_stage: Stage | null})[];
  activities: GanttActivity[];
}

export interface GanttData {
  as_of: string;
  items: GanttItem[];
}

const dayMs = 86400000;
const axisMonth = new Intl.DateTimeFormat('zh-CN', {year:'numeric', month:'short', timeZone:'UTC'});

export const ganttDay = (date: string) => Date.parse(`${date.slice(0, 10)}T00:00:00Z`) / dayMs;
const dateOf = (day: number) => new Date(day * dayMs);
export const ganttDate = (day: number) => dateOf(day).toISOString().slice(0, 10);

function monthIndex(day: number) {
  const date = dateOf(day);
  return date.getUTCFullYear() * 12 + date.getUTCMonth();
}

function firstDay(month: number) {
  const date = new Date(0);
  date.setUTCFullYear(Math.floor(month / 12), month % 12, 1);
  return date.getTime() / dayMs;
}

export function ganttScale(asOf: string, range: GanttRange, schedules: GanttItem[]) {
  const today = ganttDay(asOf);
  const endMonth = monthIndex(today) + 1;
  let startMonth = endMonth - (range === 'six' ? 6 : 3);
  if (range === 'all') {
    startMonth = endMonth - 1;
    for (const schedule of schedules) {
      for (const date of [schedule.first_activity_date, schedule.stage_changes[0]?.date]) {
        if (date) startMonth = Math.min(startMonth, monthIndex(ganttDay(date)));
      }
    }
  }
  const months = endMonth - startMonth;
  const step = months <= 18 ? 1 : months <= 72 ? 3 : 12 * Math.ceil(months / 216);
  const ticks = [];
  for (let month = startMonth; month < endMonth; month += step) {
    const start = firstDay(month);
    const end = firstDay(Math.min(month + step, endMonth));
    ticks.push({start, end, label:step < 12 ? axisMonth.format(dateOf(start)) : `${dateOf(start).getUTCFullYear()}年`});
  }
  return {start:firstDay(startMonth), end:firstDay(endMonth), today, ticks,
    minWidth:Math.max(520, Math.min(2500, ticks.length * 110))};
}

export interface GanttPoint {day: number; stage: Stage | null; activities: GanttActivity[]}
export interface GanttPeriod {
  start: number; end: number; switchDay?: number; stage: Stage; ongoing: boolean; points: GanttPoint[];
}

export function ganttPeriods(schedule: GanttItem, asOf: string, archivedAt: string | null | undefined, currentStage: Stage | null) {
  const today = ganttDay(asOf);
  const archiveEnd = archivedAt ? Math.min(ganttDay(archivedAt), today) + 1 : null;
  const end = archiveEnd ?? today + 1;
  const periods: GanttPeriod[] = [];
  const adjustmentDates = new Set(schedule.stage_changes
    .filter(change => change.from_stage?.id !== change.stage?.id).map(change => change.date));
  const observedStages = new Map<string, GanttActivity>();
  // A dated adjustment takes precedence. Otherwise the last staged record that day supplies the boundary.
  for (const activity of schedule.activities) {
    if (activity.stage && !adjustmentDates.has(activity.date)) observedStages.set(activity.date, activity);
  }
  const entries = [...schedule.stage_changes, ...observedStages.values()].sort((a, b) =>
    a.date.localeCompare(b.date) || (a.added_order ?? 0) - (b.added_order ?? 0));
  let entered: {day: number; stage: Stage; canContinue: boolean} | undefined;

  for (const entry of entries) {
    const day = ganttDay(entry.date);
    if (!(day <= today)) continue;
    const {stage} = entry;
    const adjustment = 'from_stage' in entry;
    if (adjustment && stage?.id === entry.from_stage?.id) {
      if (stage && entered?.stage.id === stage.id) entered.stage = stage;
      continue;
    }
    if (stage && entered?.stage.id === stage.id) {
      if (adjustment) {
        entered.stage = stage;
        entered.canContinue = true;
      }
      continue;
    }
    if (entered && entered.day < end) {
      const exit = Math.min(end, Math.max(entered.day + 1, day));
      periods.push({start:entered.day, end:exit, switchDay:day < end ? day : undefined,
        stage:entered.stage, ongoing:false, points:[]});
    }
    const followsAnotherStage = entered !== undefined && entered.day < day;
    entered = stage ? {day, stage, canContinue:adjustment || (followsAnotherStage && stage.id === currentStage?.id)} : undefined;
  }
  if (entered?.canContinue && entered.day < end) {
    const stage = currentStage?.id === entered.stage.id ? currentStage : entered.stage;
    periods.push({start:entered.day, end, stage, ongoing:archiveEnd === null, points:[]});
  }

  const points: GanttPoint[] = [];
  const pointsByDayAndStage = new Map<string, GanttPoint>();
  for (const activity of schedule.activities) {
    const day = ganttDay(activity.date);
    if (!(day <= today)) continue;
    const period = periods.find(period => period.start <= day && day < period.end
      && (!activity.stage || period.stage.id === activity.stage.id));
    const stage = period?.stage ?? activity.stage;
    const key = `${day}:${stage?.id ?? ''}`;
    const point = pointsByDayAndStage.get(key);
    if (point) {
      point.activities.push(activity);
    } else {
      const marker = {day, stage, activities:[activity]};
      pointsByDayAndStage.set(key, marker);
      (period?.points ?? points).push(marker);
    }
  }
  return {periods, points};
}

export function ganttLanes(periods: GanttPeriod[]) {
  const lanes: GanttPeriod[][] = [];
  for (const period of periods) {
    const lane = lanes.find(items => items[items.length - 1].end <= period.start);
    if (lane) lane.push(period);
    else lanes.push([period]);
  }
  return lanes;
}
