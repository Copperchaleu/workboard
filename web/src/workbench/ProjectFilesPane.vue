<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue';
import { FolderOpened, Refresh, Search, Upload } from '@element-plus/icons-vue';
import { droppedAttachments, selectedFiles, type Attachment } from '../attachments';
import { api, messageOf, openFile, prepareProjectFiles, projectFilesPath, revision, settings, upload } from './client';
import type { FileItem, MatterKind } from './types';
import FileSummary from './FileSummary.vue';

interface ProjectFolder {
  record_id: number;
  path: string;
  available: boolean;
  issue: string | null;
  files: FileItem[];
}

interface ProjectFiles {
  primary_record_id: number | null;
  folders: ProjectFolder[];
}

const props = defineProps<{ projectId: number; kind: MatterKind; fileQuery?: string }>();
const listing = shallowRef<ProjectFiles>();
const query = ref('');
const loading = ref(false);
const busy = ref<'open' | 'import' | 'pick' | 'relocate'>();
const readError = ref('');
const actionError = ref('');
const relocateTarget = shallowRef<ProjectFolder>();
const relocatePath = ref('');
const relocateError = ref('');
let projectScope: AbortController;
let activeRead: AbortController | undefined;

const endpoint = computed(() => projectFilesPath(props.projectId, props.kind));
const workspace = computed(() => settings.value?.workspace);
const folders = computed(() => listing.value?.folders ?? []);
const primary = computed(() => folders.value.find(folder => folder.record_id === listing.value?.primary_record_id));
const canUsePrimary = computed(() => Boolean(listing.value && (primary.value?.available ?? workspace.value)));
const hasFiles = computed(() => folders.value.some(folder => folder.files.length));
const search = computed(() => query.value.trim().normalize('NFC').toLocaleLowerCase());
const groups = computed(() => folders.value.map(folder => ({
  folder,
  files: search.value ? folder.files.filter(file => file.relative_path.normalize('NFC').toLocaleLowerCase().includes(search.value)) : folder.files,
})).filter(({ folder, files }) => {
  if (files.length) return true;
  if (folder === primary.value) return false;
  return !folder.available || Boolean(folder.issue) || (!search.value && props.kind === 'collection');
}));
const hasMatches = computed(() => groups.value.some(group => group.files.length));
const relocateOpen = computed({
  get: () => Boolean(relocateTarget.value),
  set: open => { if (!open) relocateTarget.value = undefined; },
});

watch(endpoint, (_path, _previous, onCleanup) => {
  const scope = new AbortController();
  projectScope = scope;
  onCleanup(() => { scope.abort(); activeRead?.abort(); });
  listing.value = undefined;
  query.value = props.fileQuery ?? '';
  busy.value = undefined;
  actionError.value = '';
  relocateTarget.value = undefined;
  void refresh();
}, { immediate: true, flush: 'sync' });
watch(() => props.fileQuery, value => { query.value = value ?? ''; });
watch([workspace, revision], () => { void refresh(); });

async function refresh() {
  activeRead?.abort();
  const request = new AbortController();
  activeRead = request;
  loading.value = true;
  readError.value = '';
  try {
    const result = await api<ProjectFiles>(endpoint.value, { signal: request.signal });
    if (!request.signal.aborted) listing.value = result;
  } catch (reason) {
    if (!request.signal.aborted) readError.value = messageOf(reason);
  } finally {
    if (!request.signal.aborted) loading.value = false;
  }
}

async function usePrimary(attachments?: Attachment[] | Promise<Attachment[]>) {
  if (!canUsePrimary.value || busy.value) return;
  const { signal } = projectScope;
  busy.value = attachments ? 'import' : 'open';
  actionError.value = '';
  let refreshAfter = false;
  try {
    const items = await attachments;
    if (signal.aborted || items?.length === 0) return;
    const previous = listing.value?.primary_record_id;
    refreshAfter = Boolean(items);
    const recordId = await prepareProjectFiles(props.projectId, props.kind, signal);
    refreshAfter ||= recordId !== previous;
    if (signal.aborted) return;
    if (items) await upload(recordId, items);
    else await openFile(recordId);
  } catch (reason) {
    if (!signal.aborted) actionError.value = messageOf(reason);
  } finally {
    if (!signal.aborted && refreshAfter) await refresh();
    if (!signal.aborted) busy.value = undefined;
  }
}

function choose(event: Event) {
  const input = event.target as HTMLInputElement;
  const items = selectedFiles(Array.from(input.files ?? []));
  input.value = '';
  void usePrimary(items);
}

function drop(event: DragEvent) {
  if (event.dataTransfer && canUsePrimary.value && !busy.value) {
    void usePrimary(droppedAttachments(event.dataTransfer));
  }
}

function beginRelocate(folder: ProjectFolder) {
  relocatePath.value = folder.path;
  relocateError.value = '';
  relocateTarget.value = folder;
}

async function pickFolder() {
  if (busy.value) return;
  const { signal } = projectScope;
  busy.value = 'pick';
  relocateError.value = '';
  try {
    const { path } = await api<{ path: string | null }>('/pick-directory', { data: {}, signal });
    if (!signal.aborted && path) relocatePath.value = path;
  } catch (reason) {
    if (!signal.aborted) relocateError.value = messageOf(reason);
  } finally {
    if (!signal.aborted) busy.value = undefined;
  }
}

async function relocate() {
  const target = relocateTarget.value;
  const path = relocatePath.value.trim();
  if (!target || !path || busy.value) return;
  const { signal } = projectScope;
  busy.value = 'relocate';
  relocateError.value = '';
  try {
    await api(`/records/${target.record_id}/relocate`, { data: { path }, signal });
    if (signal.aborted) return;
    relocateOpen.value = false;
    await refresh();
  } catch (reason) {
    if (!signal.aborted) relocateError.value = messageOf(reason);
  } finally {
    if (!signal.aborted) busy.value = undefined;
  }
}
</script>

<template>
  <section class="panel stack" aria-label="本地文件" :aria-busy="loading">
    <div class="panel-title">
      <h2>本地文件</h2>
      <div class="actions">
        <el-button size="small" :icon="FolderOpened" :loading="busy === 'open'" :disabled="!canUsePrimary || Boolean(busy)" @click="usePrimary()">打开文件夹</el-button>
        <el-button size="small" :disabled="!primary || Boolean(busy)" @click="primary && beginRelocate(primary)">重新定位</el-button>
        <el-button size="small" :icon="Refresh" :loading="loading" :disabled="Boolean(busy)" @click="refresh()">刷新文件</el-button>
      </div>
    </div>

    <el-alert v-if="readError" :title="readError" type="error" :closable="false" show-icon />
    <el-alert v-if="actionError && actionError !== readError" :title="actionError" type="error" :closable="false" show-icon />
    <p v-if="primary?.path" class="file-path">{{ primary.path }}</p>
    <p v-else-if="listing && workspace" class="muted">首次打开文件夹或导入时创建主目录。</p>
    <p v-else-if="listing" class="muted">请先在<a href="#settings">工作台设置</a>中选择本机工作目录。</p>
    <el-alert v-if="primary && (!primary.available || primary.issue)" :title="primary.issue || '主目录暂不可访问，请检查磁盘连接或重新定位。'"
      type="warning" :closable="false" />

    <div class="drop-zone" @dragover.prevent @drop.prevent.stop="drop">
      <label class="file-choice" :class="{ disabled: !canUsePrimary || busy }">
        <el-icon aria-hidden="true"><Upload /></el-icon>选择文件<input type="file" multiple :disabled="!canUsePrimary || Boolean(busy)" @change="choose" />
      </label>
      <span v-if="busy === 'import'" class="muted" role="status">正在导入文件…</span>
      <span v-else-if="canUsePrimary" class="muted">或将文件、文件夹拖到此处</span>
    </div>
    <el-input v-if="hasFiles || query" v-model="query" :prefix-icon="Search" aria-label="搜索文件" placeholder="搜索文件名" clearable class="field-control" />

    <div v-if="groups.length" class="project-folders">
      <div v-for="{ folder, files } in groups" :key="folder.record_id" class="project-folder">
        <div v-if="folder.record_id !== primary?.record_id" class="panel-title project-folder-title">
          <p class="file-path">{{ folder.path }}</p>
          <div class="actions">
            <el-button size="small" :aria-label="`打开文件夹 ${folder.path}`" :disabled="!folder.available" @click="openFile(folder.record_id)">打开文件夹</el-button>
            <el-button size="small" :aria-label="`重新定位 ${folder.path}`" :disabled="Boolean(busy)" @click="beginRelocate(folder)">重新定位</el-button>
          </div>
        </div>
        <h3 v-else-if="folders.length > 1">主目录</h3>
        <el-alert v-if="folder.record_id !== primary?.record_id && (!folder.available || folder.issue)"
          :title="folder.issue || '文件夹暂不可访问，请检查磁盘连接或重新定位。'" type="warning" :closable="false" />
        <ul v-if="files.length" class="line-list">
          <li v-for="file in files" :key="file.id">
            <FileSummary :file="file" :unavailable="!file.available && folder.available" />
            <el-button link type="primary" :disabled="!file.available || !folder.available"
              :aria-label="`打开 ${file.relative_path}${folders.length > 1 ? ' · ' + folder.path : ''}`" @click="openFile(folder.record_id, file.id)">打开</el-button>
          </li>
        </ul>
      </div>
    </div>
    <p v-if="listing && !loading && !hasMatches && (workspace || folders.length || search)" class="muted">{{ search ? '没有匹配文件' : '暂无本地文件' }}</p>

    <el-dialog v-model="relocateOpen" title="重新定位文件夹" width="min(94vw, 600px)"
      :close-on-click-modal="false" :show-close="!busy" :close-on-press-escape="!busy">
      <div class="stack">
        <el-alert v-if="relocateError" :title="relocateError" type="error" :closable="false" show-icon />
        <div class="actions">
          <el-input v-model="relocatePath" aria-label="目录绝对路径" placeholder="输入本机绝对路径" :disabled="Boolean(busy)" class="field-control" />
          <el-button :loading="busy === 'pick'" :disabled="Boolean(busy)" @click="pickFolder">选择文件夹</el-button>
        </div>
      </div>
      <template #footer>
        <el-button :disabled="Boolean(busy)" @click="relocateOpen = false">取消</el-button>
        <el-button type="primary" :loading="busy === 'relocate'" :disabled="!relocatePath.trim() || Boolean(busy)" @click="relocate">确认路径</el-button>
      </template>
    </el-dialog>
  </section>
</template>

<style scoped>
.project-folders, .project-folder { display: grid; gap: 8px; min-width: 0; }
.project-folder + .project-folder { border-top: 1px solid var(--stroke); padding-top: 10px; }
.project-folder-title { flex-wrap: wrap; }
.project-folder-title .file-path { flex: 1 1 15rem; min-width: 0; }
</style>
