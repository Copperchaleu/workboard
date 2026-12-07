import { reactive, ref, shallowRef } from 'vue';
import { ElMessage, ElMessageBox } from 'element-plus';
import { folderPayload, type Attachment } from '../attachments';
import type { MatterKind, Project, RecordItem, Settings } from './types';

const projectApiVersion = 1;
export const settings = shallowRef<Settings | null>(null);
export const projects = shallowRef<Project[]>([]);
export const revision = ref(0);
export const savingProjectStars = reactive(new Set<number>());
let projectStarRevision = 0;

export class ApiError extends Error {
  constructor(readonly status: number, message: string) { super(message); }
}
export const messageOf = (reason: unknown) => reason instanceof Error ? reason.message : String(reason);

interface ApiOptions {
  method?: string;
  data?: unknown;
  raw?: BodyInit;
  headers?: Record<string,string>;
  signal?: AbortSignal;
}

async function request(path: string, options: ApiOptions) {
  const { data, raw, signal } = options;
  let response: Response;
  try {
    response = await fetch('/api' + path, {
      method: options.method ?? (data !== undefined || raw !== undefined ? 'POST' : 'GET'),
      headers: { ...(data !== undefined ? {'Content-Type': 'application/json'} : {}),
        ...(settings.value ? {'X-Workboard-Token': settings.value.token} : {}), ...options.headers },
      body: data !== undefined ? JSON.stringify(data) : raw, signal,
    });
  } catch (reason) {
    if (signal?.aborted) throw reason;
    throw new Error('无法连接本机工作台服务，请检查服务是否正在运行。');
  }
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    const detail = payload?.detail;
    throw new ApiError(response.status, typeof detail === 'string' ? detail : Array.isArray(detail)
      ? detail.map((item: {msg: string}) => item.msg).join('、') : '操作失败，请重试（' + response.status + '）。');
  }
  return response;
}

export async function api<T>(path: string, options: ApiOptions = {}): Promise<T> {
  const response = await request(path, options);
  return await response.json().catch(() => null) as T;
}

export async function apiBlob(path: string, options: ApiOptions = {}) {
  return (await request(path, options)).blob();
}

export const today = (date = new Date()) => [date.getFullYear(), String(date.getMonth() + 1).padStart(2,'0'), String(date.getDate()).padStart(2,'0')].join('-');
export const newKey = () => crypto.randomUUID();
export async function loadSettings() {
  const result = await api<Settings>('/settings');
  if (result?.project_api_version !== projectApiVersion) {
    throw new Error('当前网页与后台服务版本不一致。请使用工作台启动脚本重启服务，然后刷新页面。');
  }
  settings.value = result;
}
export async function refreshProjects(): Promise<void> {
  const starRevision = projectStarRevision;
  const updatedProjects = await api<Project[]>('/projects');
  if (starRevision !== projectStarRevision) return refreshProjects();
  projects.value = updatedProjects;
}
export async function setProjectStar(id: number, starred: boolean) {
  if (savingProjectStars.has(id)) return;
  savingProjectStars.add(id);
  try {
    const result = await api<Pick<Project, 'starred'>>(`/projects/${id}/star`, {method:'PUT', data:{starred}});
    projectStarRevision += 1;
    projects.value = projects.value.map(project => project.id === id ? {...project, starred:result.starred} : project);
  } finally { savingProjectStars.delete(id); }
}
export async function changed() {
  await refreshProjects();
  revision.value += 1;
}
export function fail(reason: unknown) { ElMessage.error({message: messageOf(reason), duration: 5000}); }
export async function confirmAction(text: string) {
  try {
    await ElMessageBox.confirm(text, '确认操作', {type: 'warning', confirmButtonText: '确认', cancelButtonText: '取消'});
    return true;
  } catch { return false; }
}
export const projectFilesPath = (projectId: number, kind: MatterKind) => `/projects/${projectId}/${kind}-files`;

export async function prepareProjectFiles(projectId: number, kind: MatterKind, signal?: AbortSignal) {
  const result = await api<{record_id:number}>(projectFilesPath(projectId, kind) + '/primary', {method:'POST', signal});
  return result.record_id;
}

export async function upload(recordId: number, attachments: Attachment[]) {
  for (const item of attachments) {
    const headers: Record<string,string> = {'X-Workboard-Filename': encodeURIComponent(item.name)};
    if (item.kind === 'file') {
      headers['Content-Type'] = 'application/octet-stream';
      await api<RecordItem>(`/records/${recordId}/files`, {raw: item.file, headers});
    } else {
      const {body, manifestSize} = folderPayload(item);
      headers['Content-Type'] = 'application/octet-stream';
      headers['X-Workboard-Manifest-Size'] = String(manifestSize);
      await api<RecordItem>(`/records/${recordId}/folders`, {raw: body, headers});
    }
  }
}
export async function openFile(recordId: number, fileId?: number) {
  try { await api(`/records/${recordId}/open`, {data: fileId ? {file_id:fileId} : {}}); }
  catch (reason) { fail(reason); }
}
