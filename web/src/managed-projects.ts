import type { Kind } from './shared';

export const projectStatuses = {
  pending: '未开始',
  active: '进行中',
  paused: '已暂停',
  done: '已完成',
} as const;
export type ProjectStatus = keyof typeof projectStatuses;

export interface ManagedProject {
  id: number;
  subject: string;
  company: string;
  title: string;
  project_number: string;
  status: ProjectStatus;
  note: string;
}

export interface LegacyProjectPlan {
  id: number;
  title: string;
  planned_date: string | null;
  completed_date: string | null;
  status: ProjectStatus;
}

export interface ProjectActivity {
  id: string;
  date: string;
  title: string;
  note: string;
  payment: string | null;
  promise_date: string | null;
  type: 'hearing' | 'event' | 'quick_note' | 'milestone';
  record_id: number;
  record_kind: Kind;
  record_number: string;
}

export interface ProjectSummary extends ManagedProject {
  latest_milestone: ProjectActivity | null;
  latest_activity: ProjectActivity | null;
}

export interface ProjectDetail extends ProjectSummary {
  timeline: ProjectActivity[];
  legacy_plans: LegacyProjectPlan[];
}

export interface ProjectRecordTarget {
  project: ManagedProject;
  kind: Kind;
}

export const managedProjectHref = (id: number) => '#projects/' + id;
export const activityRecordHref = (activity: ProjectActivity) => '#' + activity.record_kind + '/' + activity.record_id;

export function activityLabel(activity: ProjectActivity) {
  switch (activity.type) {
    case 'milestone': return '里程碑';
    case 'quick_note': return '随心记';
    case 'event':
      if (activity.payment !== null) return activity.note ? '沟通进展与回款' : '回款';
      return '沟通进展';
    case 'hearing': return '开庭或仲裁';
  }
}
