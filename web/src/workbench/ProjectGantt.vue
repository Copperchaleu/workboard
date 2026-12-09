<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue';
import { StarFilled } from '@element-plus/icons-vue';
import { ElLink, ElPopover, ElTooltip } from 'element-plus';
import { api, messageOf, revision, today } from './client';
import { ganttDate, ganttLanes, ganttPeriods, ganttScale,
  type GanttData, type GanttItem, type GanttPeriod, type GanttPoint, type GanttRange } from './project-gantt';
import { projectHref, type Project } from './types';

const props = defineProps<{projects: Project[]; filtered: Project[]; checked: Set<number>; refreshKey: number}>();
const range = defineModel<GanttRange>('range', {required:true});
const emit = defineEmits<{select: [projectId: number, checked: boolean]}>();
const report = shallowRef<GanttData>();
const loading = ref(false);
const error = ref('');
const retry = ref(0);
const scrollPanel = ref<HTMLElement>();

watch(scrollPanel, panel => {
  if (panel && range.value === 'three') panel.scrollLeft = panel.scrollWidth - panel.clientWidth;
}, {flush:'post'});

watch([revision, () => props.refreshKey, retry], async (_values, _previous, onCleanup) => {
  const controller = new AbortController();
  onCleanup(() => controller.abort());
  loading.value = true;
  error.value = '';
  try {
    const data = await api<GanttData>('/projects/gantt', {signal:controller.signal});
    if (!controller.signal.aborted) report.value = data;
  } catch (reason) {
    if (!controller.signal.aborted) error.value = messageOf(reason);
  } finally {
    if (!controller.signal.aborted) loading.value = false;
  }
}, {immediate:true});

const asOf = computed(() => report.value?.as_of ?? today());
const byProject = computed(() => new Map(report.value?.items.map(item => [item.project_id, item])));
const scale = computed(() => ganttScale(asOf.value, range.value,
  props.filtered.map(project => byProject.value.get(project.id)).filter((item): item is GanttItem => Boolean(item))));

interface ChartLane {periods: GanttPeriod[]; points: GanttPoint[]}
const rows = computed(() => props.projects.map(project => {
  const schedule = byProject.value.get(project.id);
  const {start, end} = scale.value;
  const history = schedule ? ganttPeriods(schedule, asOf.value, project.archived_at, project.current_stage) : {periods:[], points:[]};
  const inRange = (point: GanttPoint) => point.day >= start && point.day < end;
  const periods = history.periods.filter(period => period.start < end && period.end > start);
  const lanes: ChartLane[] = ganttLanes(periods).map(periods => ({
    periods, points:periods.flatMap(period => period.points.filter(inRange)),
  }));
  for (const point of history.points.filter(inRange)) {
    const freeLane = lanes.find(lane => !lane.periods.some(period => period.start <= point.day && point.day < period.end)
      && !lane.points.some(other => other.day === point.day));
    if (freeLane) freeLane.points.push(point);
    else lanes.push({periods:[], points:[point]});
  }
  return {project, lanes, hasDates: Boolean(history.periods.length || history.points.length)};
}));

function coordinate(day: number) {
  const {start, end} = scale.value;
  return `${(day - start) * 100 / (end - start)}%`;
}

function intervalStyle(from: number, until: number) {
  return {left:coordinate(Math.max(from, scale.value.start)), right:`calc(100% - ${coordinate(Math.min(until, scale.value.end))})`};
}

function periodLabel(period: GanttPeriod) {
  const start = ganttDate(period.start);
  const end = ganttDate(period.switchDay ?? period.end - 1);
  const endLabel = period.switchDay === undefined ? end : `${end} 切换`;
  const dates = period.ongoing ? `${start} 至今` : start === end ? start : `${start} 至 ${endLabel}`;
  return `${period.stage.name} · ${dates} · ${period.end - period.start} 天`;
}

function pointLabel(point: GanttPoint) {
  const detail = point.activities.length === 1 ? point.activities[0].label : `${point.activities.length} 条进展`;
  return [ganttDate(point.day), point.stage?.name, detail].filter(Boolean).join(' · ');
}
</script>

<template>
  <section aria-label="甘特图">
    <div class="gantt-toolbar">
      <div class="gantt-range">
        <el-select v-model="range" size="small" aria-label="甘特图日期范围">
          <el-option label="近3个月" value="three" />
          <el-option label="近6个月" value="six" />
          <el-option label="全部日期" value="all" />
        </el-select>
        <span v-if="report" class="muted">{{ ganttDate(scale.start) }} 至 {{ ganttDate(scale.end - 1) }}</span>
      </div>
      <div class="gantt-key muted" aria-label="时间轴图例">
        <span><i class="key-bar" aria-hidden="true" />实际阶段</span>
        <span><i class="key-point" aria-hidden="true" />进展记录</span>
        <span><i class="key-today" aria-hidden="true" />今天</span>
      </div>
    </div>
    <div v-if="error" class="gantt-message stack">
      <el-alert :title="error" type="error" :closable="false" show-icon />
      <div><el-button size="small" @click="retry++">重新读取甘特图</el-button></div>
    </div>
    <el-skeleton v-else-if="loading && !report" class="gantt-message" :rows="4" animated />
    <el-empty v-else-if="!rows.length" description="暂无符合条件的项目" :image-size="62" />
    <div v-else ref="scrollPanel" class="gantt-scroll" role="region" aria-label="项目阶段甘特图" tabindex="0" v-loading="loading">
      <div class="gantt-grid" :style="{'--gantt-min-axis':`${scale.minWidth}px`}">
        <div class="gantt-row gantt-header">
          <div class="gantt-company-cell">对方单位</div>
          <div class="gantt-project-cell">项目名称</div>
          <div class="gantt-track">
            <span v-for="tick in scale.ticks" :key="tick.start" class="gantt-month" :style="intervalStyle(tick.start, tick.end)">{{ tick.label }}</span>
          </div>
        </div>
        <div v-for="row in rows" :key="row.project.id" class="gantt-row" :data-project="row.project.id">
          <div class="gantt-company-cell">
            <span class="counterparty-name clamp" :title="row.project.company || undefined">{{ row.project.company || '—' }}</span>
          </div>
          <div class="gantt-project-cell">
            <el-checkbox :model-value="checked.has(row.project.id)" :aria-label="`选择项目「${row.project.title}」`"
              @change="emit('select', row.project.id, $event === true)" />
            <div class="gantt-project-name">
              <div class="gantt-project-title">
                <el-icon v-if="row.project.starred" class="gantt-star" aria-label="星标项目"><StarFilled /></el-icon>
                <a class="table-title" :href="projectHref(row.project.id)">{{ row.project.title }}</a>
              </div>
              <span class="muted gantt-stage-label" :style="{'--stage-color':row.project.current_stage?.color || '#64748b'}">
                {{ row.project.current_stage?.name || '未设置阶段' }}
              </span>
            </div>
          </div>
          <div class="gantt-track">
            <span v-for="tick in scale.ticks.slice(1)" :key="tick.start" class="gantt-divider" :style="{left:coordinate(tick.start)}" aria-hidden="true" />
            <span class="gantt-today" :style="{left:coordinate(scale.today + 0.5)}" aria-hidden="true" />
            <span v-if="!row.lanes.length" class="gantt-unknown muted">
              {{ row.hasDates ? '当前时段暂无记录' : '日期待补' }}
            </span>
            <div v-for="(lane, index) in row.lanes" :key="index" class="gantt-lane">
              <ElTooltip v-for="period in lane.periods" :key="period.start" :content="periodLabel(period)" :show-after="250">
                <a class="gantt-bar" :class="{'gantt-bar-short':period.end - period.start <= 2}"
                  :style="{...intervalStyle(period.start, period.end), '--stage-color':period.stage.color || '#64748b'}"
                  :href="projectHref(row.project.id)" :aria-label="periodLabel(period)">
                  <span>{{ period.stage.name }} · {{ period.end - period.start }} 天</span>
                </a>
              </ElTooltip>
              <ElPopover v-for="point in lane.points" :key="point.day" trigger="click" placement="top" width="min(280px, calc(100vw - 24px))">
                <div class="gantt-point-detail">
                  <strong>{{ ganttDate(point.day) }}<template v-if="point.stage"> · {{ point.stage.name }}</template></strong>
                  <ul>
                    <li v-for="activity in point.activities" :key="activity.id">{{ activity.label }}</li>
                  </ul>
                  <ElLink type="primary" :href="projectHref(row.project.id)">查看项目</ElLink>
                </div>
                <template #reference>
                  <button type="button" class="gantt-point" :class="{'gantt-point-multiple':point.activities.length > 1}"
                    :style="{left:coordinate(point.day + 0.5), '--stage-color':point.stage?.color || '#64748b'}"
                    :aria-label="pointLabel(point)" :title="pointLabel(point)">
                    <span v-if="point.activities.length > 1" aria-hidden="true">{{ point.activities.length }}</span>
                  </button>
                </template>
              </ElPopover>
            </div>
          </div>
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.gantt-toolbar, .gantt-range, .gantt-key, .gantt-key > span { display:flex; align-items:center; flex-wrap:wrap; gap:8px; }
.gantt-toolbar { justify-content:space-between; padding:10px 15px; border-top:1px solid var(--stroke); }
.gantt-range .el-select { width:110px; }
.gantt-key { gap:14px; }
.gantt-key > span { gap:5px; white-space:nowrap; }
.gantt-key i { display:inline-block; }
.key-bar { width:15px; height:6px; border-radius:2px; background:var(--brand); }
.key-point { width:7px; height:7px; border-radius:50%; background:var(--subtle); }
.key-today { width:1px; height:11px; background:var(--brand); }
.gantt-message { padding:18px; }
.gantt-scroll { max-width:100%; overflow-x:auto; }
.gantt-grid { --gantt-company-width:clamp(100px, 10vw, 150px); --gantt-project-width:clamp(137px, 15vw, 220px);
  min-width:calc(var(--gantt-company-width) + var(--gantt-project-width) + var(--gantt-min-axis)); }
.gantt-row { display:grid; grid-template-columns:var(--gantt-company-width) var(--gantt-project-width) minmax(var(--gantt-min-axis), 1fr);
  border-top:1px solid var(--stroke); }
.gantt-company-cell, .gantt-project-cell { position:sticky; z-index:4; display:flex; align-items:center; gap:8px; min-width:0;
  padding:8px 11px; background:var(--surface); border-right:1px solid var(--stroke); }
.gantt-company-cell { inset-inline-start:0; }
.gantt-project-cell { inset-inline-start:var(--gantt-company-width); box-shadow:4px 0 6px -6px #1a345d7a; }
.gantt-project-cell > .el-checkbox { flex-shrink:0; margin:0; }
.gantt-header, .gantt-header .gantt-company-cell, .gantt-header .gantt-project-cell {
  color:var(--subtle); background:var(--table-head); font-size:12px; font-weight:680;
}
.gantt-project-name { min-width:0; }
.gantt-project-title { display:flex; align-items:center; gap:5px; }
.gantt-star { flex-shrink:0; color:#976000; }
.gantt-stage-label { display:flex; align-items:center; gap:5px; overflow-wrap:anywhere; font-size:12px; }
.gantt-stage-label::before { content:''; flex-shrink:0; width:7px; height:7px; border-radius:50%; background:var(--stage-color); }
.gantt-track { position:relative; min-width:0; min-height:54px; }
.gantt-lane { position:relative; min-height:48px; }
.gantt-lane:only-of-type { min-height:54px; }
.gantt-header .gantt-track { min-height:36px; }
.gantt-month { position:absolute; inset-block:0; display:flex; align-items:center; justify-content:center; padding-inline:4px;
  overflow:hidden; white-space:nowrap; border-right:1px solid var(--stroke); font-size:13px; }
.gantt-divider, .gantt-today { position:absolute; top:0; bottom:0; width:1px; pointer-events:none; background:var(--stroke); }
.gantt-today { background:var(--brand); opacity:.45; }
.gantt-bar { position:absolute; top:50%; transform:translateY(-50%); min-width:3px; height:24px; border-radius:5px;
  overflow:hidden; font-size:12px; line-height:22px;
  color:var(--ink); border:1px solid var(--stage-color); background:var(--surface);
  background:color-mix(in srgb, var(--stage-color) 19%, var(--surface)); }
.gantt-bar > span { display:block; padding-inline:4px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.gantt-bar-short { border:0; background:transparent; }
.gantt-bar-short::before { content:''; position:absolute; inset-inline:0; top:50%; transform:translateY(-50%); height:0;
  padding-top:min(6px, 50%); border-radius:2px; background:var(--stage-color); }
.gantt-bar-short > span { display:none; }
.gantt-point { position:absolute; top:calc(50% - 12px); transform:translate(-50%, -50%); z-index:2; cursor:pointer;
  width:10px; height:10px; padding:0; border:2px solid var(--surface); border-radius:999px;
  background:var(--stage-color); box-shadow:0 0 0 1px var(--stage-color); }
.gantt-point-multiple { min-width:16px; width:auto; height:16px; padding-inline:3px; border-width:1px;
  color:var(--ink); background:var(--surface); font-size:10px; font-weight:700; line-height:14px; }
.gantt-point-detail { overflow-wrap:anywhere; }
.gantt-point-detail ul { max-height:210px; overflow:auto; padding:0 0 0 18px; margin:8px 0; }
.gantt-point-detail li + li { margin-top:5px; }
.gantt-unknown { position:absolute; top:50%; left:12px; transform:translateY(-50%); background:var(--surface); padding-inline:5px; }
@media (max-width:690px) {
  .gantt-toolbar { padding-inline:11px; }
  .gantt-grid { --gantt-company-width:77px; --gantt-project-width:115px; }
  .gantt-company-cell, .gantt-project-cell { gap:5px; padding-inline:6px; font-size:12px; }
  .gantt-stage-label { font-size:11px; }
}
</style>
