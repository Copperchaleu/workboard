export const kinds = ['contract', 'archive', 'collection', 'litigation'] as const;
export type Kind = typeof kinds[number];
export type MatterKind = 'collection' | 'litigation';
export type MatterStatus = 'active' | 'closed' | 'transferred';
export type Page = 'todos' | 'projects' | Kind | 'accounts' | 'registry' | 'settings';
export type Tab = 'overview' | Kind;
export const labels: Record<Page, string> = {
  todos: '我的待办', projects: '项目管理', contract: '合同审核', archive: '档案库',
  collection: '法务催款', litigation: '诉讼仲裁', accounts: '工作账号', registry: '工商管理', settings: '工作台设置',
};
export const collectionRecordLabels = {
  title: '法催记录',
  createAction: '新建记录',
  createTitle: '新建法催记录',
  editTitle: '编辑法催记录',
  empty: '暂无法催记录',
} as const;
export const projectPriorityTypes = {
  优先级1: 'danger',
  优先级2: 'warning',
  优先级3: 'primary',
  优先级4: 'info',
} as const;
export type ProjectPriority = keyof typeof projectPriorityTypes;

export const projectContactFields = [
  {key:'owner_name', label:'对接人', max:200},
  {key:'owner_contact', label:'对接人联系方式', max:500},
  {key:'counterparty_contact_name', label:'对方联系人', max:200},
  {key:'counterparty_contact', label:'对方联系方式', max:500},
] as const;
export const projectInstitutionFields = [
  {key:'court_name', label:'诉讼仲裁机构', max:200},
  {key:'court_contact_name', label:'机构联系人', max:200},
  {key:'court_contact', label:'机构联系方式', max:500},
] as const;

export interface Stage { id: string; name: string; color?: string }
export interface FileItem { id: number; name: string; relative_path: string; size?: number; available: boolean }
export interface EventItem {
  id: number; event_date: string; note: string; payment: string | null; promise_date?: string | null;
  category?: string; appointment_date?: string | null; attachments?: FileItem[];
  stage?: Stage | null;
}
export interface RecordItem {
  id: number; kind: Kind; title: string; subject: string; company: string; contract_number: string;
  contract_type: string | null; amount: string | null; date: string; sales: string;
  status?: MatterStatus | null; hearing_date?: string | null; progress?: string; priority?: string;
  sales_name?: string; sales_contact?: string; client_name?: string; client_contact?: string;
  court_name?: string; court_contact_name?: string; court_contact?: string;
  issue?: string | null; folder_name?: string; path?: string; available?: boolean; file_count?: number;
  parent_contract_id?: number | null; case_number?: string;
  files?: FileItem[]; timeline?: EventItem[]; recovered_amount?: string;
  latest_communication?: {event_date: string; note: string} | null;
  next_promise_date?: string | null;
  version_status?: 'draft' | 'approved' | 'signed' | null;
  version_number?: number | null; version_date?: string | null; archive_count?: number;
  managed_project?: {id: number; title: string}; matched_files?: string[];
  linked_to_deleted_project?: boolean;
}

export interface Activity {
  id: string; date: string; type: 'event' | 'quick_note' | 'hearing' | 'milestone' | 'project_note' | 'stage_change' | 'appointment' | 'project_appointment' | 'contract_version' | 'receipt';
  added_order?: number;
  title: string; note: string; payment: string | null; promise_date: string | null;
  record_id: number | null; record_kind: Kind | null; record_number: string | null; note_id?: number;
  category?: string; appointment_date?: string | null; attachments?: FileItem[];
  version_id?: number; version_status?: string;
  stage?: Stage | null; from_stage?: Stage | null; to_stage?: Stage | null;
}
export interface Todo {
  id: number; title: string; note: string; due_date: string | null; done: boolean;
  record_id: number | null; project_id?: number | null; project?: RecordItem | null;
  managed_project?: {id:number; title:string; subject:string; company:string} | null;
  parent_id?: number; subtasks?: Todo[];
}
export interface Project extends Record<(typeof projectContactFields | typeof projectInstitutionFields)[number]['key'], string> {
  id: number; title: string; subject: string; company: string; project_number: string; note: string;
  priority: ProjectPriority | '';
  starred: boolean;
  contract_amount: string | null;
  records: RecordItem[]; current_stage: Stage | null; next_todo: Todo | null; next_hearing: Activity | null;
  archived_at?: string | null;
  latest_milestone: Activity | null; latest_activity: Activity | null;
  latest_collection_activity?: Activity | null; next_collection_promise_date?: string | null;
  latest_litigation_activity?: Activity | null;
}
export interface ProjectDetail extends Project {
  received_amount: string;
  stages: Stage[]; current_stage_id: string | null; timeline: Activity[];
  legacy_plans: { id: number; title: string; planned_date: string | null; completed_date: string | null }[];
}
export interface Settings {
  project_api_version: number;
  workspace: string | null; subjects: string[]; navigation_order: Page[]; contract_types: string[];
  backup_dir: string; backup_time: string; backup_keep: number; last_backup: string | null;
  backup_error: string | null; token: string;
}

export const recordTitle = (record: Partial<RecordItem>) => record.title || record.contract_type || record.contract_number || '未命名记录';
export const projectOptionLabel = (project: Pick<Project, 'title' | 'project_number' | 'company'>) =>
  [project.title, project.project_number, project.company].filter(Boolean).join(' · ');
export const projectHref = (id: number, tab: Tab = 'overview', from: Page = 'projects', recordId?: number) =>
  `#projects/${id}/${tab}?from=${from}${recordId ? '&record=' + recordId : ''}`;

export const editableProgress = (item: Activity) => ['event', 'quick_note', 'project_note'].includes(item.type);

export function progressPath(projectId: number, item: Activity) {
  if (item.type === 'project_note') return `/projects/${projectId}/notes/${item.note_id}`;
  const id = item.id.split(':').at(-1);
  return item.type === 'quick_note' ? `/quick-notes/${id}` : `/records/${item.record_id}/events/${id}`;
}
