<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, reactive, ref, shallowRef, watch } from 'vue';
import { ArrowDown, ArrowRight, Memo, Plus, Search } from '@element-plus/icons-vue';
import { ElMessage } from 'element-plus';
import ProjectIdentity from './ProjectIdentity.vue';
import ProgressForm from './ProgressForm.vue';
import StageTag from './StageTag.vue';
import TextField from './TextField.vue';
import TodoSubtaskList from './TodoSubtaskList.vue';
import { api, changed, confirmAction, fail, messageOf, newKey, projects, revision, today } from './client';
import { kinds, labels, progressPath, projectHref, projectOptionLabel, recordTitle, type Activity, type Kind, type Project, type RecordItem, type Todo } from './types';

type Deadline = 'today' | 'soon' | 'overdue';
type TodoStatus = '' | 'open' | 'done';
type Recent = Activity & {project_id:number; project_title:string};
type LegacyNote = {id:number;event_date:string;note:string;project:RecordItem;linked_to_deleted_project?:boolean};
type Result<T> = {items:T[]; has_more:boolean};
const props = defineProps<{projectId?:number; recordId?:number; jumpToNotes?:boolean}>();
const pageSize = 15;
const statusChoices = [{label:'全部',value:''},{label:'未完成',value:'open'},{label:'已完成',value:'done'}];
const deadlineChoices: {key:'all'|Deadline; label:string}[] = [
  {key:'all',label:'全部待办'}, {key:'today',label:'今日截止'}, {key:'soon',label:'未来三天'}, {key:'overdue',label:'已经逾期'},
];
const query = ref('');
const ledger = ref<Kind>();
const status = ref<TodoStatus>('');
const deadline = ref<Deadline>();
const currentDay = ref(today());
const dayLabel = new Intl.DateTimeFormat('zh-CN', {month:'long',day:'numeric',weekday:'long'});
const currentDayLabel = computed(() => dayLabel.format(new Date(currentDay.value + 'T12:00:00')));
const rows = shallowRef<Todo[]>([]);
const expandedTodos = reactive(new Set<number>());
const page = ref(1);
const loading = ref(true);
const error = ref('');
const updateKey = ref(0);
const saving = ref(false);
const pending = ref<number>();
const selected = shallowRef<Todo>();
const editorParentId = ref<number>();
const editorOpen = ref(false);
const detailOpen = ref(false);
const editorTitle = computed(() => editorParentId.value ? (selected.value ? '编辑子项' : '新增子项') :
  (selected.value ? '编辑待办' : '新增待办'));
const todoForm = reactive({title:'',note:'',due_date:'',projectId:undefined as number|undefined,recordId:undefined as number|undefined});
const recordProgress = ref(false);
const progressSaving = ref(false);
const progressEditor = ref<InstanceType<typeof ProgressForm>>();
const legacyKind = ref<Kind>();
const legacyRecord = shallowRef<RecordItem>();
const legacyChoices = shallowRef<RecordItem[]>([]);
const legacyLoading = ref(false);
let legacySearch: AbortController | undefined;
let requestId = newKey();
const scope = computed(() => projects.value.find(item => item.id === props.projectId || (!props.projectId && props.recordId && item.records.some(record => record.id === props.recordId))));
const scopeRecord = computed(() => scope.value?.records.find(row => row.id === props.recordId));
const linkedRecords = computed(() => projects.value.find(item => item.id === todoForm.projectId)?.records ?? []);
const displayStatus = computed({get:() => deadline.value ? 'open' : status.value,
  set:(value:TodoStatus) => { status.value=value; deadline.value=undefined; page.value=1; }});
const filtered = computed(() => Boolean(query.value.trim() || ledger.value || status.value || deadline.value));

const notesPanel = ref<HTMLElement>();
const recent = shallowRef<Recent[]>([]);
const recentLoading = ref(true);
const recentError = ref('');
const noteEditor = shallowRef<{activity:Recent; project:Project}>();
const noteOpen = ref(false);
const legacyNotes = shallowRef<LegacyNote[]>([]);
const notesPage = ref(0);
const hasLegacyNotes = ref(true);
const notesError = ref('');
const notesLoading = ref(false);
const legacyNote = shallowRef<LegacyNote>();
const legacyNoteOpen = ref(false);
const legacyForm = reactive({event_date:'',note:''});
const linkedRecordIds = computed(() => new Set(projects.value.flatMap(project => project.records.map(row => row.id))));
const projectById = computed(() => new Map(projects.value.map(project => [project.id, project])));
const unlinkedNotes = computed(() => legacyNotes.value.filter(note => !note.linked_to_deleted_project && !linkedRecordIds.value.has(note.project.id)));
const recordHref = (record:RecordItem) => `#${record.kind}/${record.id}`;
const recordLabel = (record:RecordItem) => [labels[record.kind], recordTitle(record), record.contract_number].filter(Boolean).join(' · ');
function jumpToNotes() {
  notesPanel.value?.scrollIntoView({behavior:'smooth',block:'start'});
  notesPanel.value?.focus({preventScroll:true});
}
watch(() => props.jumpToNotes, (jump) => { if (jump) void nextTick(jumpToNotes); }, {immediate:true});

let dateTimer: number | undefined;
const updateDay = () => { currentDay.value = today(); };
onMounted(() => {
  dateTimer = window.setInterval(updateDay, 30000);
  window.addEventListener('focus', updateDay);
});
onUnmounted(() => {
  window.clearInterval(dateTimer);
  window.removeEventListener('focus', updateDay);
  legacySearch?.abort();
});
const soonEnd = computed(() => {
  const date = new Date(currentDay.value + 'T12:00:00');
  date.setDate(date.getDate() + 3);
  return today(date);
});
function deadlineGroup(row:Todo): Deadline | undefined {
  if (row.done || !row.due_date) return;
  if (row.due_date < currentDay.value) return 'overdue';
  if (row.due_date === currentDay.value) return 'today';
  if (row.due_date <= soonEnd.value) return 'soon';
}
const counts = computed(() => {
  const result = {all:rows.value.length,today:0,soon:0,overdue:0};
  for (const row of rows.value) {
    const group = deadlineGroup(row);
    if (group) result[group] += 1;
  }
  return result;
});
const matching = computed(() => rows.value.filter(row => deadline.value ? deadlineGroup(row) === deadline.value :
  !status.value || row.done === (status.value === 'done')));
const displayed = computed(() => matching.value.slice((page.value - 1) * pageSize, page.value * pageSize));
watch(matching, (items) => { page.value = Math.min(page.value, Math.max(1, Math.ceil(items.length / pageSize))); });
watch([query,ledger,() => props.projectId,() => props.recordId], () => { page.value=1; });
watch([query,ledger,() => props.projectId,() => props.recordId,revision,updateKey], (_next, _old, onCleanup) => {
  const controller = new AbortController();
  const params = new URLSearchParams();
  if (query.value.trim()) params.set('q',query.value.trim());
  if (ledger.value) params.set('kind',ledger.value);
  if (props.projectId) params.set('project_id',String(props.projectId));
  if (props.recordId) params.set('record_id',String(props.recordId));
  loading.value = true;
  error.value = '';
  const timer = window.setTimeout(async () => {
    try {
      const result = await api<Todo[]>('/todos?' + params,{signal:controller.signal});
      if (!controller.signal.aborted) rows.value = result;
    }
    catch (reason) { if (!controller.signal.aborted) error.value = messageOf(reason); }
    finally { if (!controller.signal.aborted) loading.value=false; }
  }, query.value.trim() ? 150 : 0);
  onCleanup(() => { window.clearTimeout(timer); controller.abort(); });
},{immediate:true});
watch([revision,updateKey], async (_next,_old,onCleanup) => {
  const controller = new AbortController();
  recentLoading.value = true;
  recentError.value = '';
  onCleanup(() => controller.abort());
  try {
    const result = await api<Recent[]>('/projects/recent-progress',{signal:controller.signal});
    if (!controller.signal.aborted) recent.value = result;
  }
  catch (reason) { if (!controller.signal.aborted) recentError.value = messageOf(reason); }
  finally { if (!controller.signal.aborted) recentLoading.value=false; }
},{immediate:true});

function chooseDeadline(key:'all'|Deadline) {
  if (key === 'all') status.value='';
  deadline.value = key === 'all' || deadline.value === key ? undefined : key;
  page.value=1;
}
function clearFilters() {
  query.value=''; ledger.value=undefined; status.value=''; deadline.value=undefined; page.value=1;
}
function completedSubtasks(row:Todo) { return row.subtasks?.filter(task => task.done).length ?? 0; }
function toggleSubtasks(id:number) {
  if (expandedTodos.has(id)) expandedTodos.delete(id);
  else expandedTodos.add(id);
}
function edit(row?:Todo, parentId = row?.parent_id) {
  selected.value=row;
  editorParentId.value=parentId;
  const projectId = row ? row.managed_project?.id : scope.value?.id ?? props.projectId;
  const record = row?.project ?? (row ? undefined : scopeRecord.value);
  Object.assign(todoForm,{title:row?.title ?? '',note:row?.note ?? '',due_date:row?.due_date ?? '',
    projectId,recordId:record?.id});
  legacyRecord.value = projectId ? undefined : record;
  legacyKind.value = legacyRecord.value?.kind;
  legacyChoices.value = legacyRecord.value ? [legacyRecord.value] : [];
  requestId = newKey();
  recordProgress.value=false;
  detailOpen.value=false;
  editorOpen.value=true;
  if (!parentId && !row && props.recordId && !record && !projectId) {
    void api<RecordItem>(`/records/${props.recordId}`).then(value => {
      if (!editorOpen.value || selected.value || todoForm.projectId || todoForm.recordId) return;
      todoForm.recordId=value.id;
      legacyKind.value=value.kind;
      legacyRecord.value=value;
      legacyChoices.value=[value];
    }).catch(fail);
  }
}
function selectProject() {
  todoForm.recordId=undefined;
  legacyKind.value=undefined;
  legacyRecord.value=undefined;
  legacyChoices.value=[];
  legacySearch?.abort();
}
function toggleRecordProgress(enabled:boolean) {
  if (!enabled) {
    const draft = progressEditor.value?.todoDraft();
    if (draft) {
      if (draft.projectId !== todoForm.projectId) selectProject();
      Object.assign(todoForm, draft);
    }
  }
  recordProgress.value=enabled;
}
function finishProgressTodo() {
  editorOpen.value=false;
  ElMessage.success('已保存进展和待办');
}
async function searchLegacy(text = '') {
  legacySearch?.abort();
  if (!legacyKind.value) { legacyLoading.value=false; return; }
  const controller = new AbortController();
  legacySearch=controller;
  legacyLoading.value=true;
  try {
    const params = new URLSearchParams({kind:legacyKind.value,q:text});
    const result = await api<Result<RecordItem>>('/todos/projects?' + params,{signal:controller.signal});
    if (!controller.signal.aborted) {
      const existing = legacyRecord.value;
      legacyChoices.value = existing && !result.items.some(row => row.id === existing.id) ? [existing,...result.items] : result.items;
    }
  } catch (reason) { if (!controller.signal.aborted) fail(reason); }
  finally { if (legacySearch === controller) legacyLoading.value=false; }
}
function chooseLegacyKind() {
  todoForm.recordId=undefined; legacyRecord.value=undefined; legacyChoices.value=[];
  void searchLegacy();
}
async function persistTodo() {
  if (!todoForm.title.trim() || saving.value) return;
  saving.value=true;
  try {
    const recordId = typeof todoForm.recordId === 'number' ? todoForm.recordId : null;
    const projectId = typeof todoForm.projectId === 'number' ? todoForm.projectId : null;
    const payload = {title:todoForm.title.trim(),note:todoForm.note.trim(),due_date:todoForm.due_date || null};
    const row = selected.value;
    const parentId = editorParentId.value;
    if (row) {
      const links = parentId || (recordId === (row.project?.id ?? null) && projectId === (row.managed_project?.id ?? null))
        ? {} : {record_id:recordId,project_id:projectId};
      await api(`/todos/${row.id}`,{method:'PATCH',data:{...payload,...links}});
    } else {
      const links = parentId ? {parent_id:parentId} : {record_id:recordId,project_id:projectId};
      await api('/todos',{data:{...payload,...links,request_id:requestId}});
    }
    editorOpen.value=false;
    ElMessage.success(parentId ? '已保存子项' : row ? '已保存待办' : '已新增待办');
    if (parentId) {
      expandedTodos.add(parentId);
      await openParent(parentId);
    }
    await changed();
  } catch (reason) { fail(reason); }
  finally { saving.value=false; }
}
function view(row:Todo) { selected.value=row; detailOpen.value=true; }
function replaceTodo(updated:Todo) {
  rows.value=rows.value.map(item => item.id === updated.id ? updated : item);
  if (selected.value?.id === updated.id) selected.value=updated;
}
async function refreshParent(parentId:number) {
  const parent = await api<Todo>(`/todos/${parentId}`);
  replaceTodo(parent);
  return parent;
}
async function openParent(parentId:number) {
  try { view(await refreshParent(parentId)); }
  catch (reason) { fail(reason); }
}
async function toggle(row:Todo) {
  if (pending.value !== undefined || row.subtasks?.length) return;
  pending.value=row.id;
  try {
    const updated = await api<Todo>(`/todos/${row.id}`,{method:'PATCH',data:{done:!row.done}});
    replaceTodo(updated);
    if (row.parent_id) await refreshParent(row.parent_id);
    await changed();
  } catch (reason) { fail(reason); }
  finally { pending.value=undefined; }
}
async function removeTodo(row:Todo) {
  const prompt = row.subtasks?.length ? `删除待办「${row.title}」及其 ${row.subtasks.length} 个子项？` :
    `删除${row.parent_id ? '子项' : '待办'}「${row.title}」？`;
  if (pending.value !== undefined || !await confirmAction(prompt)) return;
  pending.value=row.id;
  try {
    await api(`/todos/${row.id}`,{method:'DELETE'});
    rows.value=rows.value.filter(item => item.id !== row.id);
    expandedTodos.delete(row.id);
    detailOpen.value=false;
    if (row.parent_id) await openParent(row.parent_id);
    await changed();
  } catch (reason) { fail(reason); }
  finally { pending.value=undefined; }
}
function activityHref(row:Recent) { return projectHref(row.project_id,row.record_kind ?? 'overview','todos',row.record_id ?? undefined); }
async function editRecent(activity:Recent) {
  try {
    const project = projects.value.find(row => row.id === activity.project_id) ?? await api<Project>(`/projects/${activity.project_id}`);
    noteEditor.value={activity,project};
    noteOpen.value=true;
  } catch (reason) { fail(reason); }
}
async function removeRecent(activity:Recent) {
  if (!await confirmAction('删除这条进展？')) return;
  try { await api(progressPath(activity.project_id, activity),{method:'DELETE'}); await changed(); }
  catch (reason) { fail(reason); }
}
async function loadLegacyNotes() {
  if (notesLoading.value) return;
  const next = notesPage.value + 1;
  notesLoading.value=true;
  notesError.value='';
  try {
    const result = await api<Result<LegacyNote>>('/quick-notes?page=' + next);
    legacyNotes.value=next === 1 ? result.items : [...legacyNotes.value,...result.items];
    notesPage.value=next;
    hasLegacyNotes.value=result.has_more;
  } catch (reason) { notesError.value=messageOf(reason); }
  finally { notesLoading.value=false; }
}
function revealLegacyNotes(event:Event) {
  if ((event.target as HTMLDetailsElement).open && !notesPage.value) void loadLegacyNotes();
}
function editLegacy(row:LegacyNote) {
  legacyNote.value=row;
  Object.assign(legacyForm,{event_date:row.event_date,note:row.note});
  legacyNoteOpen.value=true;
}
async function saveLegacy() {
  if (!legacyNote.value || !legacyForm.note.trim() || !legacyForm.event_date || saving.value) return;
  saving.value=true;
  try {
    const saved = await api<LegacyNote>(`/quick-notes/${legacyNote.value.id}`,{method:'PUT',data:legacyForm});
    legacyNotes.value=legacyNotes.value.map(row => row.id === saved.id ? saved : row);
    legacyNoteOpen.value=false;
    await changed();
  } catch (reason) { fail(reason); }
  finally { saving.value=false; }
}
async function removeLegacy(row:LegacyNote) {
  if (!await confirmAction('删除这条历史随心记？')) return;
  try {
    await api(`/quick-notes/${row.id}`,{method:'DELETE'});
    legacyNotes.value=legacyNotes.value.filter(note => note.id !== row.id);
    await changed();
  } catch (reason) { fail(reason); }
}
</script>

<template>
  <div class="todo-workspace page">
    <header class="page-heading todo-page-heading">
      <div><a v-if="props.projectId || props.recordId" href="#todos" class="todo-back">返回全部待办</a>
        <h1>{{ props.projectId || props.recordId ? '项目待办' : '我的待办' }}</h1>
        <a v-if="scope" :href="projectHref(scope.id,scopeRecord?.kind ?? 'overview','todos',scopeRecord?.id)" class="muted">{{ scope.title }}</a>
        <time v-else class="muted" :datetime="currentDay">{{ currentDayLabel }}</time>
      </div>
      <el-button class="todo-jump" :icon="Memo" @click="jumpToNotes">记一条</el-button>
    </header>
    <div class="detail-grid todo-grid">
      <div class="stack todo-main">
        <div class="metric-grid todo-metrics" aria-label="待办截止概览">
          <button v-for="metric in deadlineChoices" :key="metric.key" type="button" :data-deadline="metric.key"
            :aria-pressed="metric.key === 'all' ? !deadline && !status : deadline === metric.key" @click="chooseDeadline(metric.key)">
            <span>{{ metric.label }}</span><strong>{{ loading || error ? '—' : counts[metric.key] }}</strong>
          </button>
        </div>
        <section class="panel stack todo-list-panel" aria-label="待办列表">
          <header class="panel-title todo-list-heading">
            <div class="todo-list-title">
              <h2>待办列表</h2>
              <span class="muted">{{ loading ? '正在读取…' : `${matching.length} 项` }}</span>
            </div>
            <el-button type="primary" :icon="Plus" @click="edit()">新增待办</el-button>
          </header>
          <div class="todo-filters">
            <el-input v-model="query" :prefix-icon="Search" clearable placeholder="搜索待办、备注、项目或编号" aria-label="搜索待办" />
            <el-select v-model="ledger" clearable placeholder="全部来源" aria-label="筛选关联台账" class="field-control">
              <el-option v-for="kind in kinds" :key="kind" :value="kind" :label="labels[kind]" />
            </el-select>
          </div>
          <div class="actions todo-status"><el-segmented v-model="displayStatus" :options="statusChoices" aria-label="按待办状态筛选" />
            <el-button v-if="filtered" link type="primary" @click="clearFilters">清空条件</el-button></div>
          <div v-if="error" class="stack"><el-alert type="error" :closable="false" :title="error" />
            <div><el-button size="small" @click="updateKey++">重新读取</el-button></div></div>
          <el-skeleton v-else-if="loading && !rows.length" :rows="4" animated />
          <p v-else-if="!matching.length" class="muted todo-empty">{{ filtered ? '没有符合筛选条件的待办。' : '暂无待办。可登记需要跟进的事项。' }}</p>
          <ul v-else class="todo-rows" aria-label="待办事项">
            <li v-for="row in displayed" :key="row.id" :class="{'todo-finished':row.done}">
              <div class="todo-row">
                <el-checkbox :model-value="row.done" :indeterminate="!row.done && completedSubtasks(row) > 0"
                  :disabled="pending !== undefined || Boolean(row.subtasks?.length)"
                  :aria-label="`${row.subtasks?.length ? '由子项更新完成状态' : row.done ? '撤销完成' : '标为完成'} ${row.title}`" @change="toggle(row)" />
                <div class="todo-description"><button type="button" class="todo-title-button" @click="view(row)">{{ row.title }}</button>
                  <p v-if="row.note" class="muted todo-preview">{{ row.note }}</p>
                  <ProjectIdentity :company="row.managed_project?.company || row.project?.company" :title="row.managed_project?.title"
                    :href="row.managed_project ? projectHref(row.managed_project.id,'overview','todos') : undefined" />
                  <p v-if="row.project" class="todo-associations">
                    <a :href="row.managed_project ? projectHref(row.managed_project.id,row.project.kind,'todos',row.project.id) : recordHref(row.project)">{{ labels[row.project.kind] }} · {{ recordTitle(row.project) }}</a>
                  </p>
                  <el-button v-if="row.subtasks?.length" link type="primary" size="small" class="todo-subtasks-toggle"
                    :aria-expanded="expandedTodos.has(row.id)" :aria-controls="`todo-subtasks-${row.id}`"
                    :icon="expandedTodos.has(row.id) ? ArrowDown : ArrowRight" @click="toggleSubtasks(row.id)">
                    子项 {{ completedSubtasks(row) }}/{{ row.subtasks.length }}
                  </el-button>
                </div>
                <div class="todo-row-side"><time v-if="row.due_date" :datetime="row.due_date" :class="deadlineGroup(row) === 'overdue' ? 'todo-overdue' : 'muted'">{{ row.due_date }}</time>
                  <span v-else class="muted">无截止日期</span>
                  <el-button link type="primary" @click="edit(row)">编辑</el-button></div>
              </div>
              <TodoSubtaskList v-if="row.subtasks?.length" v-show="expandedTodos.has(row.id)" :id="`todo-subtasks-${row.id}`"
                class="todo-row-subtasks" :items="row.subtasks" :day="currentDay" :disabled="pending !== undefined" @open="view" @toggle="toggle" />
            </li>
          </ul>
          <el-pagination v-if="matching.length > pageSize" v-model:current-page="page" :page-size="pageSize" :total="matching.length" layout="prev, pager, next" small />
        </section>
      </div>

      <aside ref="notesPanel" class="stack todo-notes" tabindex="-1" aria-label="随心记">
        <section class="panel stack">
          <header class="panel-title"><h2>随心记</h2></header>
          <ProgressForm :project="scope" :context="scopeRecord?.kind === 'collection' || scopeRecord?.kind === 'litigation' ? scopeRecord.kind : 'general'"
            shortcut @saved="updateKey++" />
        </section>
        <section class="panel stack" aria-label="最近进展">
          <header class="panel-title"><h2>最近进展</h2></header>
          <el-alert v-if="recentError" type="error" :closable="false" :title="recentError" />
          <div v-if="recentError"><el-button size="small" @click="updateKey++">重新读取</el-button></div>
          <el-skeleton v-if="recentLoading && !recent.length" :rows="3" animated />
          <p v-else-if="!recent.length && !recentError" class="muted todo-empty">暂无项目进展。</p>
          <ol v-else-if="recent.length" class="todo-note-list">
            <li v-for="row in recent" :key="row.id">
              <div class="todo-note-header">
                <ProjectIdentity :company="projectById.get(row.project_id)?.company" :title="row.project_title" :href="activityHref(row)" />
                <time :datetime="row.date" class="muted">{{ row.date }}</time></div>
              <p>{{ row.note }}</p>
              <div v-if="row.stage || row.record_kind || row.category || row.promise_date || row.appointment_date" class="actions todo-note-meta muted">
                <StageTag v-if="row.stage" :stage="row.stage" />
                <span v-else-if="row.record_kind">{{ labels[row.record_kind] }}</span>
                <span v-if="row.category">{{ row.category }}</span>
                <span v-if="row.promise_date">承诺付款 {{ row.promise_date }}</span>
                <span v-if="row.appointment_date">庭期 {{ row.appointment_date }}</span>
              </div>
              <div class="actions todo-note-actions">
                <el-button link type="primary" @click="editRecent(row)">编辑</el-button>
                <el-button link type="danger" @click="removeRecent(row)">删除</el-button></div>
            </li>
          </ol>
          <details class="todo-older-notes" @toggle="revealLegacyNotes">
            <summary>未关联项目的历史随心记</summary>
            <el-alert v-if="notesError" type="error" :title="notesError" :closable="false" />
            <ol v-if="unlinkedNotes.length" class="todo-note-list">
              <li v-for="row in unlinkedNotes" :key="row.id">
                <div class="todo-note-header"><a :href="recordHref(row.project)">{{ recordTitle(row.project) }}</a>
                  <time :datetime="row.event_date" class="muted">{{ row.event_date }}</time></div>
                <ProjectIdentity :company="row.project.company" />
                <p>{{ row.note }}</p>
                <div class="actions todo-note-actions"><el-button link type="primary" @click="editLegacy(row)">编辑</el-button>
                  <el-button link type="danger" @click="removeLegacy(row)">删除</el-button></div>
              </li>
            </ol>
            <p v-else-if="!notesLoading && !hasLegacyNotes" class="muted">暂无未关联项目的随心记。</p>
            <el-button v-if="hasLegacyNotes || notesError" size="small" :loading="notesLoading" @click="loadLegacyNotes()">{{ notesError ? '重试' : '加载更多' }}</el-button>
          </details>
        </section>
      </aside>
    </div>

    <el-drawer v-model="editorOpen" :title="editorTitle" size="min(100%, 560px)" :close-on-click-modal="false"
      :close-on-press-escape="!saving && !progressSaving" :show-close="!saving && !progressSaving">
      <el-checkbox v-if="!selected && !editorParentId" :model-value="recordProgress" :disabled="saving || progressSaving"
        class="todo-progress-option" @change="toggleRecordProgress($event === true)">同时记录项目进展</el-checkbox>
      <ProgressForm v-if="recordProgress" ref="progressEditor" :initial-todo="todoForm"
        @saving="progressSaving=$event" @saved="finishProgressTodo" />
      <el-form v-else label-position="top" class="form-grid" :disabled="saving" @submit.prevent="persistTodo">
        <el-form-item :label="editorParentId ? '子项标题' : '待办标题'" class="span-all" required>
          <TextField v-model="todoForm.title" :label="editorParentId ? '子项标题' : '待办标题'" :maxlength="200" />
        </el-form-item>
        <el-form-item label="截止日期"><el-date-picker v-model="todoForm.due_date" aria-label="截止日期" value-format="YYYY-MM-DD" class="field-control" /></el-form-item>
        <template v-if="!editorParentId">
          <el-form-item label="所属项目" class="span-all"><el-select v-model="todoForm.projectId" filterable clearable placeholder="选择项目，可留空" aria-label="所属项目" class="field-control" @change="selectProject">
            <el-option v-for="item in projects" :key="item.id" :value="item.id" :label="projectOptionLabel(item)" /></el-select></el-form-item>
          <el-form-item v-if="todoForm.projectId && linkedRecords.length" label="关联业务记录" class="span-all"><el-select v-model="todoForm.recordId" filterable clearable aria-label="关联业务记录" class="field-control">
            <el-option v-for="item in linkedRecords" :key="item.id" :value="item.id" :label="recordLabel(item)" /></el-select></el-form-item>
          <el-form-item v-if="!todoForm.projectId" label="关联台账类型"><el-select v-model="legacyKind" clearable placeholder="可留空" aria-label="关联台账类型" class="field-control" @change="chooseLegacyKind">
            <el-option v-for="kind in kinds" :key="kind" :value="kind" :label="labels[kind]" /></el-select></el-form-item>
          <el-form-item v-if="!todoForm.projectId && legacyKind" label="关联台账记录" class="span-all"><el-select v-model="todoForm.recordId" filterable remote clearable :loading="legacyLoading"
            placeholder="搜索名称、主体或编号" aria-label="关联台账记录" class="field-control" :remote-method="searchLegacy" @change="legacyRecord = legacyChoices.find(row => row.id === todoForm.recordId)">
            <el-option v-for="item in legacyChoices" :key="item.id" :value="item.id" :label="recordLabel(item)" /></el-select></el-form-item>
        </template>
        <el-form-item label="备注" class="span-all"><el-input v-model="todoForm.note" type="textarea" :rows="4" :maxlength="10000" aria-label="待办备注" /></el-form-item>
      </el-form>
      <template #footer><el-button :disabled="saving || progressSaving" @click="editorOpen=false">取消</el-button>
        <el-button v-if="!recordProgress" type="primary" :loading="saving" :disabled="!todoForm.title.trim()" @click="persistTodo">
          {{ editorParentId ? '保存子项' : '保存待办' }}
        </el-button></template>
    </el-drawer>
    <el-drawer v-model="detailOpen" title="待办详情" size="min(100%, 520px)">
      <div v-if="selected" class="stack todo-detail">
        <div v-if="selected.parent_id"><el-button link type="primary" :disabled="pending !== undefined" @click="openParent(selected.parent_id)">返回父待办</el-button></div>
        <h2>{{ selected.title }}</h2>
        <p class="muted">{{ selected.done ? '已完成' : '未完成' }} · {{ selected.due_date || '无截止日期' }}</p>
        <ProjectIdentity :company="selected.managed_project?.company || selected.project?.company" :title="selected.managed_project?.title"
          :href="selected.managed_project ? projectHref(selected.managed_project.id,'overview','todos') : undefined" />
        <p v-if="selected.project" class="todo-associations"><a :href="selected.managed_project ? projectHref(selected.managed_project.id,selected.project.kind,'todos',selected.project.id) : recordHref(selected.project)">{{ recordLabel(selected.project) }}</a></p>
        <p v-if="selected.note" class="todo-full-note">{{ selected.note }}</p>
        <div class="actions"><el-button v-if="!selected.subtasks?.length" type="primary" :disabled="pending !== undefined" @click="toggle(selected)">{{ selected.done ? '撤销完成' : '标为完成' }}</el-button>
          <el-button @click="edit(selected)">编辑</el-button><el-button type="danger" plain :disabled="pending !== undefined" @click="removeTodo(selected)">删除</el-button></div>
        <section v-if="!selected.parent_id" class="stack todo-detail-subtasks" aria-label="待办子项">
          <header class="panel-title">
            <div class="todo-list-title"><h3>子项</h3><span v-if="selected.subtasks?.length" class="muted">{{ completedSubtasks(selected) }}/{{ selected.subtasks.length }} 已完成</span></div>
            <el-button size="small" :icon="Plus" :disabled="pending !== undefined" @click="edit(undefined, selected.id)">新增子项</el-button>
          </header>
          <TodoSubtaskList v-if="selected.subtasks?.length" :items="selected.subtasks" :day="currentDay" :disabled="pending !== undefined" @open="view" @toggle="toggle" />
        </section>
      </div>
    </el-drawer>
    <el-drawer v-model="noteOpen" title="编辑项目进展" size="min(100%, 590px)" :close-on-click-modal="false">
      <ProgressForm v-if="noteOpen && noteEditor" :project="noteEditor.project" :activity="noteEditor.activity" @saved="noteOpen=false" />
    </el-drawer>
    <el-drawer v-model="legacyNoteOpen" title="编辑历史随心记" size="min(100%, 540px)" :close-on-click-modal="false">
      <el-form class="form-grid" label-position="top" :disabled="saving" @submit.prevent="saveLegacy">
        <el-form-item label="发生日期" required><el-date-picker v-model="legacyForm.event_date" value-format="YYYY-MM-DD" aria-label="发生日期" class="field-control" /></el-form-item>
        <el-form-item label="笔记内容" class="span-all" required><el-input v-model="legacyForm.note" type="textarea" :rows="5" :maxlength="10000" aria-label="笔记内容" /></el-form-item>
      </el-form>
      <template #footer><el-button :disabled="saving" @click="legacyNoteOpen=false">取消</el-button>
        <el-button type="primary" :loading="saving" :disabled="!legacyForm.note.trim() || !legacyForm.event_date" @click="saveLegacy">保存笔记</el-button></template>
    </el-drawer>
  </div>
</template>

<style scoped>
.todo-grid { display:grid; grid-template-columns:minmax(0,1.3fr) minmax(292px,1fr); align-items:start; gap:13px; }
.todo-main, .todo-notes { min-width:0; }
.todo-notes { scroll-margin-top:18px; }
.todo-notes:focus { outline:none; }
.todo-page-heading, .todo-list-heading { display:flex; justify-content:space-between; align-items:center; gap:12px; }
.todo-list-title { display:flex; align-items:baseline; flex-wrap:wrap; gap:3px 8px; }
.todo-list-heading > .el-button { flex:none; }
.todo-page-heading h1, .todo-list-heading h2, .todo-detail h2 { margin:0; }
.todo-detail p { margin:3px 0 0; }
.todo-back { display:inline-block; margin-bottom:8px; font-size:.875rem; }
.todo-jump { display:none; }
.todo-metrics { display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); gap:8px; }
.todo-metrics button { --deadline-color:var(--brand); display:grid; gap:6px; min-width:0; text-align:left; padding:10px;
  border:1px solid var(--stroke); border-radius:10px; background:var(--surface); color:var(--ink); cursor:pointer; }
.todo-metrics button[data-deadline='today'] { --deadline-color:var(--teal); }
.todo-metrics button[data-deadline='soon'] { --deadline-color:#95600e; }
.todo-metrics button[data-deadline='overdue'] { --deadline-color:var(--warning); }
.todo-metrics button:hover, .todo-metrics button[aria-pressed='true'] { border-color:var(--deadline-color); }
.todo-metrics button[aria-pressed='true'] { background:color-mix(in srgb,var(--deadline-color) 9%,var(--surface)); }
.todo-metrics button[data-deadline='overdue'] strong, .todo-overdue { color:var(--warning); }
.todo-metrics button span { display:flex; align-items:center; gap:5px; color:var(--subtle); }
.todo-metrics button span::before { content:''; width:6px; height:6px; flex:none; border-radius:50%; background:var(--deadline-color); }
.todo-metrics strong { font-size:24px; line-height:1; font-variant-numeric:tabular-nums; letter-spacing:-.035em; }
.todo-metrics span, .todo-row-side, .todo-associations, .todo-note-header time { font-size:.82rem; }
.todo-filters { display:grid; grid-template-columns:minmax(0,1fr) minmax(100px,145px); gap:8px; }
.todo-status { display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:7px; }
.todo-rows, .todo-note-list { margin:0; padding:0; list-style:none; }
.todo-rows > li { padding:11px 0; border-top:1px solid var(--el-border-color-lighter); }
.todo-row { display:grid; grid-template-columns:24px minmax(0,1fr) auto; gap:10px; }
.todo-subtasks-toggle { margin-top:4px; }
.todo-row-subtasks { margin:8px 0 0 34px; }
.todo-detail-subtasks { border-top:1px solid var(--el-border-color-light); padding-top:12px; }
.todo-detail-subtasks h3 { margin:0; font-size:1rem; }
.todo-detail-subtasks .el-button { flex:none; }
.todo-title-button { display:block; font:inherit; font-weight:650; color:var(--el-text-color-primary); text-align:left; border:0; background:none; padding:0; cursor:pointer; overflow-wrap:anywhere; }
.todo-title-button:hover { color:var(--el-color-primary); }
.todo-finished .todo-title-button { text-decoration:line-through; color:var(--el-text-color-secondary); }
.todo-preview { margin:3px 0; overflow:hidden; white-space:nowrap; text-overflow:ellipsis; font-size:.875rem; }
.todo-associations { margin-top:3px; overflow-wrap:anywhere; }
.todo-description .project-identity { margin-top:5px; }
.todo-note-header .project-identity { flex:1 1 200px; }
.todo-description :deep(.project-identity dd), .todo-note-header :deep(.project-identity dd) { font-size:13px; }
.todo-row-side { display:flex; flex-direction:column; align-items:flex-end; white-space:nowrap; }
.todo-row-side .el-button { min-height:28px; }
.todo-full-note, .todo-note-list p { white-space:pre-wrap; overflow-wrap:anywhere; }
.todo-note-list li { border-top:1px solid var(--el-border-color-lighter); padding:11px 0; }
.todo-note-list li:last-child { padding-bottom:0; }
.todo-note-list p { margin:5px 0; line-height:1.5; }
.todo-note-header { display:flex; justify-content:space-between; align-items:baseline; flex-wrap:wrap; gap:3px 8px; }
.todo-note-header a { font-weight:600; overflow-wrap:anywhere; }
.todo-note-meta { font-size:.82rem; overflow-wrap:anywhere; }
.todo-note-actions { display:flex; align-items:center; gap:8px; font-size:.82rem; }
.todo-note-actions .el-button { margin-left:0; }
.todo-progress-option { margin:0 0 12px; }
.todo-empty { margin:0; padding:12px; border:1px dashed var(--el-border-color); border-radius:7px; }
.todo-older-notes summary { cursor:pointer; font-size:.88rem; color:var(--el-text-color-secondary); }
.todo-older-notes[open] summary { margin-bottom:10px; }
@media (max-width:900px) {
  .todo-grid { grid-template-columns:minmax(0,1fr); }
  .todo-jump { display:inline-flex; }
}
@media (max-width:520px) {
  .todo-metrics { grid-template-columns:repeat(2,minmax(0,1fr)); }
  .todo-row { gap:6px; }
  .todo-row-subtasks { margin-left:30px; }
}
</style>
