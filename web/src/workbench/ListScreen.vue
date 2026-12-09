<script lang="ts">
type ProjectView = 'list' | 'gantt';
type ListMemory = {query:string; subject:string; filter:string; starredOnly:boolean; page:number; view:ProjectView; range:GanttRange};
const listMemory = new Map<string, ListMemory>();
</script>

<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue';
import { Download, List, Plus, Refresh, Search, Star, StarFilled, TrendCharts } from '@element-plus/icons-vue';
import { droppedAttachments, type Attachment } from '../attachments';
import { api, changed, confirmAction, fail, prepareProjectFiles, projects, refreshProjects, revision, savingProjectStars, setProjectStar, settings, today, upload } from './client';
import { collectionRecordLabels, labels, projectHref, projectPriorityTypes, recordTitle, type Kind, type Project, type ProjectPriority, type RecordItem, type Stage, type Tab } from './types';
import type { GanttRange } from './project-gantt';
import ProjectEditor from './ProjectEditor.vue';
import ProjectGantt from './ProjectGantt.vue';
import ProjectIdentity from './ProjectIdentity.vue';
import ProjectRowActions from './ProjectRowActions.vue';
import RecordEditor from './RecordEditor.vue';
import TextField from './TextField.vue';
import ProgressForm from './ProgressForm.vue';
import FinancePane from './FinancePane.vue';
import ProjectProgressExport from './ProjectProgressExport.vue';
import StageTag from './StageTag.vue';

type ListPage = 'projects' | Kind;
type FileDestination = {key:string; label:string} & ({recordId:number} | {projectId:number});
interface Balance {project_id:number; remaining_receivable:string; earliest_due_date:string|null}
const props = defineProps<{page:ListPage}>();
const queryState = reactive<ListMemory>({...listMemory.get(props.page) ??
  {query:'', subject:'', filter:'', starredOnly:false, page:1, view:'list', range:'three'}});
const perPage = 12;
const projectViews = [{label:'列表',value:'list',icon:List}, {label:'甘特图',value:'gantt',icon:TrendCharts}];
const ganttView = computed(() => props.page === 'projects' && queryState.view === 'gantt');
const ganttRefresh = ref(0);
const stageTemplate = ref<Stage[]>([]);
const templateLoaded = ref(props.page !== 'projects');
const projectEditorOpen = ref(false);
const editingProject = ref<Project>();
const deletingProjectId = ref<number>();
const selectedIds = ref(new Set<number>());
const exportOpen = ref(false);
const recordOpen = ref(false);
const showLegacy = ref(false);
const legacy = ref<RecordItem[]>([]);
const fileMatches = ref<RecordItem[]>([]);
const balances = ref<Record<number,Balance>>({});
const searching = ref(false);
const loading = ref(false);
const uploadOpen = ref(false);
const uploadTarget = ref<string>();
const dropFiles = ref<Attachment[]>([]);
const progressOpen = ref(false);
const financeOpen = ref(false);
const current = ref<Project>();
const mainAction = computed(() => ({projects:'新建项目',contract:'新增合同',archive:'新增档案',collection:'',litigation:''})[props.page]);
const searchPlaceholder = computed(() => ({
  projects:'搜索项目、编号或对方单位',
  contract:'搜索合同、项目或对方单位',
  archive:'搜索项目、合同编号或文件名',
  collection:'搜索项目、编号或对方单位',
  litigation:'搜索项目、编号、机构或案号',
})[props.page]);
const keyword = computed(() => queryState.query.trim().toLocaleLowerCase());
const linkedIds = computed(() => new Set(projects.value.flatMap(project => project.records.map(record => record.id))));
const archiveMatch = computed(() => new Map(fileMatches.value.map(item => [item.id,item])));
const stageFilter = (project:Project) => project.current_stage ? `stage:${project.current_stage.name}` : 'no-stage';
const projectStages = computed(() => {
  const entries = new Map<string, {key:string; label:string; color?:string}>();
  const custom = projects.value.flatMap(project => project.current_stage ? [project.current_stage] : [])
    .sort((a,b) => a.name.localeCompare(b.name, 'zh-CN'));
  for (const stage of [...stageTemplate.value, ...custom]) {
    const key = `stage:${stage.name}`;
    if (!entries.has(key)) entries.set(key, {key, label:stage.name, color:stage.color});
  }
  if (projects.value.some(project => !project.current_stage)) entries.set('no-stage', {key:'no-stage', label:'未设置阶段'});
  return [...entries.values()];
});
const filters = computed(() => props.page === 'archive' ? [['','已有档案'],['draft','待归档']]
  : props.page === 'collection' ? [['','进行中'],['closed','已结束'],['transferred','已转案件']]
  : props.page === 'litigation' ? [['','进行中'],['history','历史项目']]
  : props.page === 'projects' ? [['','全部项目'],...projectStages.value.map(stage => [stage.key,stage.label]),['due','有到期分期'],['hearings','近期庭期']]
  : [['','全部合同']]);
const kindRecords = (project:Project, kind:Kind) => project.records.filter(record => record.kind === kind);
const topicRecords = (project:Project) => {
  if (props.page === 'projects') return [];
  const rows = kindRecords(project,props.page);
  if (props.page === 'collection') return rows.filter(row =>
    (row.status ?? 'active') === (queryState.filter || 'active'));
  return rows;
};
const firstMatter = (project:Project) => [...topicRecords(project)].sort((a,b) =>
  (b.latest_communication?.event_date || b.date).localeCompare(a.latest_communication?.event_date || a.date))[0];
const soon = (date?:string|null) => Boolean(date && date >= today() && date <= today(new Date(Date.now() + 14*86400000)));

function matches(...values: (string|undefined|null)[]) {
  return !keyword.value || values.some(value => value?.toLocaleLowerCase().includes(keyword.value));
}
function projectMatches(project:Project) {
  if (!keyword.value) return true;
  if (matches(project.title,project.company,project.subject,project.project_number)) return true;
  if (props.page === 'projects' && matches(project.owner_name, project.owner_contact)) return true;
  if (props.page === 'litigation' && matches(project.court_name, project.court_contact_name)) return true;
  return (props.page === 'projects' ? project.records : kindRecords(project,props.page)).some(row =>
    matches(row.title,row.company,row.contract_number,row.contract_type,row.case_number,row.sales,row.sales_name) ||
    props.page === 'archive' && archiveMatch.value.has(row.id));
}
const projectScope = computed(() => projects.value.filter(project =>
  (!queryState.subject || project.subject === queryState.subject) && projectMatches(project) &&
  (props.page !== 'projects' || !queryState.starredOnly || project.starred)));
const stageStatistics = computed(() => {
  const counts = new Map<string, number>();
  for (const project of projectScope.value) {
    const key = stageFilter(project);
    counts.set(key, (counts.get(key) ?? 0) + 1);
  }
  return [{key:'', label:'全部项目', color:'var(--brand)', count:projectScope.value.length},
    ...projectStages.value.map(stage => ({...stage, count:counts.get(stage.key) ?? 0}))];
});
function visibleProject(project:Project) {
  if (props.page === 'projects') {
    const filter = queryState.filter;
    if (filter === 'due') {
      const due = balances.value[project.id]?.earliest_due_date;
      return Boolean(due && due <= today());
    }
    if (filter === 'hearings') return soon(project.next_hearing?.date);
    return !filter || stageFilter(project) === filter;
  }
  if (props.page === 'archive' && queryState.filter === 'draft') {
    return !project.archived_at && (project.current_stage?.id === 'archive' ||
      kindRecords(project,'contract').some(record => record.version_status === 'signed' && !record.archive_count));
  }
  if (props.page === 'litigation') {
    const historicalCases = kindRecords(project, 'litigation');
    const currentStage = project.current_stage?.id === 'litigation';
    if (queryState.filter === 'history') return !currentStage && Boolean(historicalCases.length || project.latest_litigation_activity);
    return currentStage || historicalCases.some(row => row.status === 'active');
  }
  if (props.page === 'collection' && !queryState.filter && project.current_stage?.id === 'collection') return true;
  return topicRecords(project).length > 0;
}
const rows = computed(() => projectScope.value.filter(visibleProject));
const selectedProjectIds = computed(() => [...selectedIds.value]);
const allProjectsSelected = computed(() => rows.value.length > 0 && selectedIds.value.size === rows.value.length);
const contracts = computed(() => projects.value.flatMap(project => kindRecords(project,'contract')
  .filter(row => (!queryState.subject || (row.subject || project.subject) === queryState.subject) &&
    matches(row.title,project.title,row.contract_number,row.company || project.company,row.contract_type,project.project_number,row.sales,row.sales_name))
  .map(record => ({project,record}))));
const visibleLegacy = computed(() => legacy.value.filter(item => !item.linked_to_deleted_project && !linkedIds.value.has(item.id)));
const total = computed(() => props.page === 'contract' ? contracts.value.length : rows.value.length);
const fromIndex = computed(() => (queryState.page - 1)*perPage);
const paged = computed(() => rows.value.slice(fromIndex.value,fromIndex.value + perPage));
const pagedContracts = computed(() => contracts.value.slice(fromIndex.value,fromIndex.value + perPage));
function contractRowKey(row:{record:RecordItem}) { return String(row.record.id); }
const contractHref = (project:Project, record:RecordItem) => projectHref(project.id,'contract','contract',record.id);
const recordFileKey = (id:number) => `record:${id}`;
const litigationFileKey = (id:number) => `litigation:${id}`;
const dropTargets = computed(() => projects.value.flatMap(project => {
  const records = props.page === 'projects' ? project.records : kindRecords(project, props.page);
  const destinations: FileDestination[] = records.filter(record => record.kind === 'contract' || record.kind === 'archive')
    .map(record => ({key:recordFileKey(record.id), recordId:record.id,
      label:[project.title, labels[record.kind], recordTitle(record), record.contract_number].filter(Boolean).join(' · ')}));
  if ((props.page === 'projects' || props.page === 'litigation') &&
      (project.current_stage?.id === 'litigation' || project.latest_litigation_activity || records.some(record => record.kind === 'litigation'))) {
    destinations.push({key:litigationFileKey(project.id), projectId:project.id, label:`${project.title} · 诉讼仲裁 · 本地文件`});
  }
  return destinations;
}));

watch(() => [queryState.subject,queryState.filter,queryState.query,queryState.starredOnly], () => { queryState.page=1; });
if (props.page === 'projects') watch(rows, visible => {
  if (!selectedIds.value.size) return;
  const visibleIds = new Set(visible.map(project => project.id));
  for (const id of selectedIds.value) if (!visibleIds.has(id)) selectedIds.value.delete(id);
}, {flush:'sync'});
watch([filters, templateLoaded], ([options, loaded]) => {
  if (loaded && !options.some(([key]) => key === queryState.filter)) queryState.filter = '';
}, {immediate:true});
watch(queryState, () => {listMemory.set(props.page,{...queryState});},{deep:true});
watch(total, (value) => { queryState.page = Math.min(queryState.page,Math.max(1,Math.ceil(value/perPage))); });
watch(() => [revision.value,props.page], () => { void loadLists(); },{immediate:true});
watch(keyword, (_value,_old,cleanup) => {
  fileMatches.value=[];
  if (props.page !== 'archive' || !keyword.value || !settings.value?.workspace) return;
  const controller = new AbortController();
  const timer = window.setTimeout(async () => {
    searching.value=true;
    try { const matches = await api<RecordItem[]>(`/records?kind=archive&q=${encodeURIComponent(keyword.value)}`,{signal:controller.signal});
      if (!controller.signal.aborted) fileMatches.value=matches; }
    catch (reason) { if (!controller.signal.aborted) fail(reason); }
    finally { if (!controller.signal.aborted) searching.value=false; }
  },180);
  cleanup(() => {controller.abort(); window.clearTimeout(timer); searching.value=false;});
},{immediate:true});

async function loadLists() {
  const requests: Promise<unknown>[]=[];
  if (props.page === 'projects') requests.push(api<Stage[]>('/projects/stage-template').then(stages => {
    stageTemplate.value=stages;
  }).finally(() => { templateLoaded.value=true; }));
  if (props.page === 'projects' || props.page === 'collection') requests.push(api<Balance[]>('/project-finance-totals').then(items => {
    balances.value=Object.fromEntries(items.map(item => [item.project_id,item]));
  }));
  if (props.page !== 'projects' && settings.value?.workspace) requests.push(api<RecordItem[]>(`/records?kind=${props.page}`).then(items => {legacy.value=items;}));
  for (const result of await Promise.allSettled(requests)) if (result.status === 'rejected') fail(result.reason);
}
async function refresh() {
  loading.value=true;
  try {
    if (props.page !== 'projects' && settings.value?.workspace) await api('/refresh',{data:{kind:props.page}});
    await refreshProjects(); await loadLists();
    if (props.page === 'projects') ganttRefresh.value++;
  } catch (reason) { fail(reason); }
  finally { loading.value=false; }
}
function topicHref(project:Project, action?:string) {
  const tab:Tab = props.page === 'projects' ? 'overview' : props.page;
  const fileHit = tab === 'archive' ? topicRecords(project).find(row => archiveMatch.value.get(row.id)?.matched_files?.length) : undefined;
  const record = tab === 'collection' || tab === 'litigation' ? undefined : fileHit ?? firstMatter(project);
  const base = projectHref(project.id,tab,props.page,record?.id);
  return base + (action ? '&action=' + action : '') + (fileHit ? '&file=' + encodeURIComponent(queryState.query.trim()) : '');
}
function afterProjectSaved(project:Project) {
  if (!editingProject.value) window.location.hash = projectHref(project.id);
}
function editProject(project:Project) {
  editingProject.value = project;
  projectEditorOpen.value = true;
}
function selectProject(id:number, selected:boolean) {
  if (selected) selectedIds.value.add(id);
  else selectedIds.value.delete(id);
}
function selectAllProjects(selected:boolean) {
  selectedIds.value = new Set(selected ? rows.value.map(project => project.id) : []);
}
async function toggleProjectStar(project:Project) {
  try { await setProjectStar(project.id, !project.starred); }
  catch (reason) { fail(reason); }
}
async function removeProject(project:Project) {
  if (deletingProjectId.value !== undefined) return;
  deletingProjectId.value = project.id;
  try {
    if (!await confirmAction(`删除项目「${project.title}」？项目会从列表移除，台账资料和本地原件会保留。`)) return;
    await api(`/projects/${project.id}`, {method:'DELETE'});
    await changed();
  } catch (reason) { fail(reason); }
  finally { deletingProjectId.value = undefined; }
}
function quickProgress(project:Project) { current.value=project; progressOpen.value=true; }
function quickFinance(project:Project) { current.value=project; financeOpen.value=true; }
function goRecord(record:RecordItem, id:number|null) { window.location.hash = id ? projectHref(id,record.kind,record.kind,record.id) : `#${record.kind}/${record.id}`; }
function start() {
  if (props.page === 'projects') {
    editingProject.value = undefined;
    projectEditorOpen.value = true;
  } else recordOpen.value=true;
}
function dropOnProject(event:DragEvent, project:Project) {
  const record = firstMatter(project);
  void drop(event, props.page === 'litigation' ? litigationFileKey(project.id) : record && recordFileKey(record.id));
}
async function drop(event:DragEvent, destination?:string) {
  if (!event.dataTransfer) return;
  try {
    const items = await droppedAttachments(event.dataTransfer);
    if (!items.length) return;
    if (props.page === 'collection') {
      fail(new Error('请打开项目，在「本地文件」中添加催款材料。'));
      return;
    }
    dropFiles.value=items; uploadTarget.value=destination; uploadOpen.value=true;
  } catch (reason) { fail(reason); }
}
async function saveFiles() {
  const destination = dropTargets.value.find(item => item.key === uploadTarget.value);
  if (!destination || loading.value) return;
  loading.value=true;
  try {
    const recordId = 'recordId' in destination ? destination.recordId : await prepareProjectFiles(destination.projectId, 'litigation');
    while (dropFiles.value.length) { await upload(recordId,[dropFiles.value[0]]); dropFiles.value.shift(); }
    uploadOpen.value=false;
    await changed();
  } catch (reason) { fail(reason); }
  finally { loading.value=false; }
}
</script>

<template>
  <article class="page" @dragover.prevent @drop.prevent="drop($event)">
    <header class="page-heading"><h1>{{ labels[page] }}</h1><div class="actions">
      <el-button :loading="loading" :icon="Refresh" @click="refresh">刷新</el-button>
      <el-button v-if="mainAction" type="primary" :icon="Plus" @click="start">{{ mainAction }}</el-button>
    </div></header>
    <section v-if="page === 'projects'" class="project-stage-stats" aria-label="项目阶段统计">
      <el-button v-for="stat in stageStatistics" :key="stat.key" class="project-stage-stat" :aria-pressed="queryState.filter === stat.key"
        :aria-label="`${stat.label}，${stat.count} 个项目`" :style="{'--stage-color':stat.color || '#64748b'}" @click="queryState.filter=stat.key">
        <span class="project-stat-body"><span class="project-stat-name">{{ stat.label }}</span><strong>{{ stat.count }}</strong></span>
      </el-button>
    </section>
    <section class="panel list-panel">
      <div class="list-controls">
        <TextField v-model="queryState.query" label="搜索项目或合同" :placeholder="searchPlaceholder" :choices="projects.map(item => item.title)">
          <template #prefix><el-icon><Search /></el-icon></template>
        </TextField>
        <el-select v-model="queryState.subject" clearable placeholder="全部主体" aria-label="按主体筛选" class="list-filter">
          <el-option v-for="subject in settings?.subjects" :key="subject" :value="subject" :label="subject" />
        </el-select>
        <el-select v-if="filters.length > 1" v-model="queryState.filter" :placeholder="filters[0][1]" aria-label="筛选列表范围" class="list-filter">
          <el-option v-for="filter in filters" :key="filter[0]" :value="filter[0]" :label="filter[1]" />
        </el-select>
        <el-checkbox v-if="page === 'projects'" v-model="queryState.starredOnly" class="project-star-only">仅看星标</el-checkbox>
        <el-segmented v-if="page === 'projects'" v-model="queryState.view" :options="projectViews" aria-label="项目展示方式">
          <template #default="{item}"><span class="project-view-option"><el-icon><component :is="item.icon" /></el-icon>{{ item.label }}</span></template>
        </el-segmented>
        <el-button v-if="visibleLegacy.length" link type="warning" @click="showLegacy=true">待关联 {{ visibleLegacy.length }}</el-button>
      </div>
      <div v-if="page === 'projects'" class="project-selection-toolbar">
        <div class="actions">
          <el-checkbox :model-value="allProjectsSelected" :indeterminate="selectedIds.size > 0 && !allProjectsSelected"
            :disabled="!rows.length" @change="selectAllProjects($event === true)">全选筛选结果</el-checkbox>
          <span class="muted" role="status">已选 {{ selectedIds.size }} 个项目</span>
        </div>
        <el-button type="primary" plain :icon="Download" :disabled="!selectedIds.size" @click="exportOpen=true">导出进展</el-button>
      </div>
      <ProjectGantt v-if="ganttView" v-model:range="queryState.range" :projects="paged" :filtered="rows"
        :checked="selectedIds" :refresh-key="ganttRefresh" @select="selectProject" />
      <div v-else class="table-wrap desktop-ledger" v-loading="searching || loading">
        <el-table v-if="page === 'contract'" :data="pagedContracts" :row-key="contractRowKey" empty-text="暂无符合条件的合同">
          <el-table-column label="对方单位" min-width="110"><template #default="{row}">
            <span class="counterparty-name clamp" :title="row.record.company || row.project.company || undefined">{{ row.record.company || row.project.company || '—' }}</span>
          </template></el-table-column>
          <el-table-column label="项目名称" min-width="130"><template #default="{row}">
            <a class="table-title" :href="projectHref(row.project.id,'overview','contract')">{{ row.project.title }}</a>
            <p v-if="row.project.project_number" class="muted">{{ row.project.project_number }}</p>
          </template></el-table-column>
          <el-table-column label="合同名称" min-width="146"><template #default="{row}">
            <a class="table-title" :href="contractHref(row.project,row.record)" @dragover.prevent
              @drop.prevent.stop="drop($event,recordFileKey(row.record.id))">{{ recordTitle(row.record) }}</a>
            <p v-if="row.record.contract_number" class="muted">{{ row.record.contract_number }}</p>
          </template></el-table-column>
          <el-table-column label="合同类型" min-width="92"><template #default="{row}">{{ row.record.contract_type || '—' }}</template></el-table-column>
          <el-table-column label="审核状态" min-width="104"><template #default="{row}">
            <div class="table-tags">
              <el-tag size="small" effect="light" :type="row.record.version_status === 'signed' ? 'success' : 'info'">{{ ({draft:'送审稿',approved:'已定稿',signed:'已签署'} as Record<string,string>)[row.record.version_status] || '待记录' }}</el-tag>
              <span v-if="row.record.version_number" class="muted">V{{ row.record.version_number }}</span>
            </div>
          </template></el-table-column>
          <el-table-column label="最近审核日期" min-width="112"><template #default="{row}">
            <time v-if="row.record.version_date || row.record.date" :datetime="row.record.version_date || row.record.date">{{ row.record.version_date || row.record.date }}</time>
            <span v-else class="muted">—</span>
          </template></el-table-column>
          <el-table-column label="操作" width="70" align="right"><template #default="{row}">
            <a class="action-link" :href="contractHref(row.project,row.record)">详情</a>
          </template></el-table-column>
        </el-table>
        <el-table v-else :data="paged" row-key="id" empty-text="暂无符合条件的项目">
          <el-table-column v-if="page === 'projects'" label="选择" width="42" align="center" class-name="project-choice-cell" label-class-name="project-choice-cell">
            <template #default="{row}">
              <el-checkbox :model-value="selectedIds.has(row.id)" :aria-label="`选择项目「${row.title}」`"
                @change="selectProject(row.id, $event === true)" />
            </template>
          </el-table-column>
          <el-table-column v-if="page === 'projects'" label="星标" width="42" align="center" class-name="project-choice-cell" label-class-name="project-choice-cell">
            <template #default="{row}">
              <el-button class="project-star-toggle" text circle size="small" :icon="row.starred ? StarFilled : Star"
                :aria-label="`星标项目「${row.title}」`" :aria-pressed="Boolean(row.starred)"
                :title="row.starred ? '取消星标' : '设置星标'" :loading="savingProjectStars.has(row.id)" @click="toggleProjectStar(row as Project)" />
            </template>
          </el-table-column>
          <el-table-column label="对方单位" prop="company" :min-width="page === 'projects' ? 96 : 122"><template #default="{row}">
            <span class="counterparty-name clamp" :title="row.company || undefined">{{ row.company || '—' }}</span>
          </template></el-table-column>
          <el-table-column label="项目名称" :min-width="page === 'projects' ? 126 : 155"><template #default="{row}">
            <a class="table-title" :href="topicHref(row as Project)" @dragover.prevent @drop.prevent.stop="dropOnProject($event,row as Project)">{{ row.title }}</a>
            <p v-if="row.project_number || row.subject" class="muted project-list-meta" :title="[row.project_number,row.subject].filter(Boolean).join(' · ')">{{ [row.project_number,row.subject].filter(Boolean).join(' · ') }}</p>
          </template></el-table-column>
          <el-table-column v-if="page === 'projects'" label="对接人" prop="owner_name" min-width="62"><template #default="{row}">{{ row.owner_name || '—' }}</template></el-table-column>
          <el-table-column v-if="page === 'projects'" label="阶段 / 优先级" min-width="97"><template #default="{row}">
            <div class="table-tags">
              <StageTag :stage="row.current_stage" />
              <el-tag v-if="row.priority" size="small" effect="light" :type="projectPriorityTypes[row.priority as ProjectPriority]">{{ row.priority }}</el-tag>
            </div>
          </template></el-table-column>
          <el-table-column v-if="page === 'litigation'" label="诉讼仲裁机构" min-width="160"><template #default="{row}">{{ row.court_name || '—' }}</template></el-table-column>
          <el-table-column v-if="page === 'archive'" label="归档材料" min-width="180"><template #default="{row}"><span>{{ topicRecords(row as Project).length }} 条档案</span><p class="muted clamp" v-if="keyword">{{ topicRecords(row as Project).flatMap(record => archiveMatch.get(record.id)?.matched_files ?? []).join('、') }}</p></template></el-table-column>
          <el-table-column v-if="page === 'archive'" label="最近归档" min-width="135"><template #default="{row}">{{ firstMatter(row as Project)?.date || '—' }}</template></el-table-column>
          <el-table-column v-if="page !== 'archive'" :label="page === 'collection' ? '最近记录' : '最近进展'" :min-width="page === 'projects' ? 132 : 175"><template #default="{row}">
            <template v-if="page === 'projects'"><p class="clamp">{{ row.latest_activity?.note || row.latest_milestone?.title || '—' }}</p><time class="muted">{{ row.latest_activity?.date || row.latest_milestone?.date }}</time></template>
            <template v-else-if="page === 'collection'"><p class="clamp">{{ row.latest_collection_activity?.note || row.latest_collection_activity?.category || '—' }}</p>
              <time class="muted">{{ row.latest_collection_activity?.date }}</time></template>
            <template v-else><p class="clamp">{{ row.latest_litigation_activity?.note || '—' }}</p><time class="muted">{{ row.latest_litigation_activity?.date }}</time></template>
          </template></el-table-column>
          <el-table-column v-if="page !== 'archive'" label="下一步" :min-width="page === 'projects' ? 110 : 128"><template #default="{row}">
            <template v-if="page === 'collection' && row.next_collection_promise_date"><p>跟进承诺付款</p>
              <time :class="row.next_collection_promise_date < today() ? 'overdue' : 'muted'">{{ row.next_collection_promise_date }}</time></template>
            <template v-else-if="page === 'litigation' && row.next_hearing"><p>开庭或仲裁</p><time class="muted">{{ row.next_hearing.date }}</time></template>
            <template v-else><p>{{ row.next_todo?.title || (row.next_hearing ? '开庭或仲裁' : '—') }}</p>
              <time :class="row.next_todo?.due_date && row.next_todo.due_date < today() ? 'overdue' : 'muted'">{{ row.next_todo?.due_date || row.next_hearing?.date }}</time></template>
            <p v-if="page === 'projects' && balances[row.id]?.earliest_due_date" class="muted">
              最早到期日 <time :datetime="balances[row.id].earliest_due_date ?? undefined">{{ balances[row.id].earliest_due_date }}</time>
            </p>
          </template></el-table-column>
          <el-table-column v-if="page === 'collection'" label="剩余应收" min-width="115" align="right"><template #default="{row}">
            <strong v-if="balances[row.id]" class="numeric">{{ balances[row.id].remaining_receivable }} 万元</strong><span v-else class="muted">—</span>
          </template></el-table-column>
          <el-table-column v-if="page === 'projects'" label="操作" fixed="right" align="right" width="109"><template #default="{row}">
            <ProjectRowActions :project="row as Project" :busy="deletingProjectId === row.id" @edit="editProject" @remove="removeProject" />
          </template></el-table-column>
          <el-table-column v-else label="操作" :min-width="page === 'collection' ? 146 : 106"><template #default="{row}">
            <div class="actions" v-if="(page === 'collection' || page === 'litigation') && !queryState.filter">
              <el-button link type="primary" @click="quickProgress(row as Project)">{{ page === 'collection' ? collectionRecordLabels.createAction : '记进展' }}</el-button>
              <el-button v-if="page === 'collection'" link type="primary" @click="quickFinance(row as Project)">登记到账</el-button>
            </div><a v-else class="action-link" :href="topicHref(row as Project)">查看</a></template></el-table-column>
        </el-table>
      </div>
      <div v-if="!ganttView" class="mobile-ledger" v-loading="searching || loading">
        <ul v-if="page === 'contract' && pagedContracts.length" class="mobile-projects" aria-label="合同审核列表">
          <li v-for="item in pagedContracts" :key="item.record.id">
            <ProjectIdentity :company="item.record.company || item.project.company" :title="item.project.title" :href="projectHref(item.project.id,'overview','contract')" />
            <div class="mobile-record-summary">
              <div class="mobile-record-name"><span class="muted">合同名称</span><a class="table-title" :href="contractHref(item.project,item.record)">{{ recordTitle(item.record) }}</a></div>
              <p class="muted">{{ [item.record.contract_number,item.record.contract_type,item.record.version_number ? 'V' + item.record.version_number : '',item.record.version_date || item.record.date].filter(Boolean).join(' · ') }}</p>
            </div>
          </li>
        </ul>
        <ul v-else-if="page !== 'contract' && paged.length" class="mobile-projects" :aria-label="labels[page] + '列表'">
          <li v-for="item in paged" :key="item.id">
            <div class="mobile-project-heading" :class="{'mobile-project-selectable':page === 'projects'}">
              <el-checkbox v-if="page === 'projects'" :model-value="selectedIds.has(item.id)" :aria-label="`选择项目「${item.title}」`"
                @change="selectProject(item.id, $event === true)" />
              <ProjectIdentity :company="item.company" :title="item.title" :href="topicHref(item)" />
              <el-button v-if="page === 'projects'" class="project-star-toggle" text circle size="small" :icon="item.starred ? StarFilled : Star"
                :aria-label="`星标项目「${item.title}」`" :aria-pressed="Boolean(item.starred)"
                :title="item.starred ? '取消星标' : '设置星标'" :loading="savingProjectStars.has(item.id)" @click="toggleProjectStar(item)" />
            </div>
            <p v-if="item.project_number || item.subject || (page === 'projects' && item.owner_name)" class="muted">
              {{ [item.project_number,item.subject,page === 'projects' && item.owner_name ? '对接人 ' + item.owner_name : ''].filter(Boolean).join(' · ') }}
            </p>
            <div class="actions mobile-project-stage">
              <StageTag :stage="item.current_stage" />
              <el-tag v-if="page === 'projects' && item.priority" size="small" effect="light" :type="projectPriorityTypes[item.priority]">{{ item.priority }}</el-tag>
            </div>
            <template v-if="page === 'archive'">
              <p class="muted">{{ topicRecords(item).length }} 条档案 <time v-if="firstMatter(item)?.date">{{ firstMatter(item)?.date }}</time></p>
              <p v-if="keyword" class="muted clamp">{{ topicRecords(item).flatMap(record => archiveMatch.get(record.id)?.matched_files ?? []).join('、') }}</p>
            </template>
            <template v-else-if="page === 'collection'">
              <p class="clamp">{{ item.latest_collection_activity?.note || item.latest_collection_activity?.category || collectionRecordLabels.empty }}</p>
              <p v-if="item.next_collection_promise_date" class="muted">承诺付款 <time :class="item.next_collection_promise_date < today() ? 'overdue' : undefined">{{ item.next_collection_promise_date }}</time></p>
              <p v-if="balances[item.id]" class="muted">剩余应收 <strong class="numeric">{{ balances[item.id].remaining_receivable }}</strong> 万元</p>
            </template>
            <template v-else-if="page === 'litigation'">
              <p v-if="item.court_name" class="muted">{{ item.court_name }}</p>
              <p class="clamp">{{ item.latest_litigation_activity?.note || '暂无进展' }}</p>
              <p v-if="item.next_hearing" class="muted">开庭或仲裁 <time>{{ item.next_hearing.date }}</time></p>
            </template>
            <p v-else class="clamp">{{ item.latest_activity?.note || item.latest_milestone?.title || '暂无进展' }}</p>
            <p class="muted" v-if="page !== 'archive' && (item.next_todo || (page !== 'litigation' && item.next_hearing))">
              {{ item.next_todo?.title || '开庭或仲裁' }} <time>{{ item.next_todo?.due_date || item.next_hearing?.date }}</time>
            </p>
            <p v-if="page === 'projects' && balances[item.id]?.earliest_due_date" class="muted">最早到期日 <time>{{ balances[item.id].earliest_due_date }}</time></p>
            <ProjectRowActions v-if="page === 'projects'" :project="item" :busy="deletingProjectId === item.id" @edit="editProject" @remove="removeProject" />
            <div v-else class="actions">
              <a class="action-link" :href="topicHref(item)">详情</a>
              <template v-if="!queryState.filter && (page === 'collection' || page === 'litigation')">
                <el-button link type="primary" @click="quickProgress(item)">{{ page === 'collection' ? collectionRecordLabels.createAction : '记进展' }}</el-button>
                <el-button v-if="page === 'collection'" link type="primary" @click="quickFinance(item)">登记到账</el-button>
              </template>
            </div>
          </li>
        </ul>
        <el-empty v-else :image-size="62" :description="page === 'contract' ? '暂无符合条件的合同' : '暂无符合条件的项目'" />
      </div>
      <div class="list-footer"><span class="muted">共 {{ total }} {{ page === 'contract' ? '份合同' : '个项目' }}</span>
        <el-pagination v-if="total > perPage" v-model:current-page="queryState.page" :page-size="perPage" :total="total" layout="prev, pager, next" background small /></div>
    </section>
    <ProjectEditor v-if="page === 'projects'" v-model="projectEditorOpen" :project="editingProject" @saved="afterProjectSaved" />
    <RecordEditor v-else-if="page === 'contract' || page === 'archive'" v-model="recordOpen" :kind="page" @saved="goRecord" />
    <ProjectProgressExport v-if="page === 'projects'" v-model="exportOpen" :project-ids="selectedProjectIds" />
    <el-drawer v-model="progressOpen" :title="page === 'collection' ? collectionRecordLabels.createTitle : '记录案件进展'" size="min(100%, 600px)" destroy-on-close :close-on-click-modal="false">
      <ProgressForm v-if="current" :project="current"
        :context="page === 'collection' ? 'collection' : 'litigation'" @saved="progressOpen=false" />
    </el-drawer>
    <el-drawer v-model="financeOpen" title="应收与回款" size="min(100%, 980px)" destroy-on-close>
      <FinancePane v-if="current" :project="current" :record-id="firstMatter(current)?.id" />
    </el-drawer>
    <el-drawer v-model="showLegacy" title="待关联的历史台账" size="min(100%, 580px)">
      <ul class="line-list legacy-ledger"><li v-for="item in visibleLegacy" :key="item.id">
        <ProjectIdentity :company="item.company" />
        <a class="table-title" :href="`#${item.kind}/${item.id}`">{{ recordTitle(item) }}</a>
        <span v-if="item.contract_number" class="muted">{{ item.contract_number }}</span>
      </li></ul>
    </el-drawer>
    <el-dialog v-model="uploadOpen" title="选择文件保存位置" width="min(94vw, 610px)">
      <p class="muted">{{ dropFiles.length }} 项待保存</p>
      <el-select v-model="uploadTarget" filterable class="field-control" placeholder="选择项目内的目录" aria-label="文件保存位置">
        <el-option v-for="item in dropTargets" :key="item.key" :value="item.key" :label="item.label" />
      </el-select>
      <template #footer><el-button @click="uploadOpen=false">取消</el-button><el-button type="primary" :loading="loading" :disabled="!uploadTarget" @click="saveFiles">存入文件</el-button></template>
    </el-dialog>
  </article>
</template>

<style scoped>
.project-stage-stats { display:grid; grid-template-columns:repeat(auto-fit,minmax(116px,1fr)); gap:9px; }
.project-stage-stat.el-button { justify-content:flex-start; width:100%; min-width:0; min-height:71px; height:auto;
  margin:0; padding:10px 12px; text-align:left; border-radius:10px; background:var(--surface);
  background:linear-gradient(140deg,color-mix(in srgb,var(--stage-color) 4%,var(--surface)),var(--surface) 70%); }
.project-stage-stat[aria-pressed='true'] { border-color:var(--stage-color); background:var(--brand-tint);
  background:linear-gradient(145deg,color-mix(in srgb,var(--stage-color) 11%,var(--surface)),var(--surface));
  box-shadow:inset 0 0 0 1px color-mix(in srgb,var(--stage-color) 18%,transparent); }
.project-stat-body { display:grid; gap:5px; min-width:0; }
.project-stat-name { display:flex; align-items:center; gap:7px; white-space:normal; overflow-wrap:anywhere; color:var(--subtle); }
.project-stat-name::before { content:''; flex-shrink:0; width:8px; height:8px; border-radius:50%; background:var(--stage-color); }
.project-stat-body strong { color:var(--ink); font-size:25px; line-height:1.05; letter-spacing:-.04em; font-variant-numeric:tabular-nums; }
.project-selection-toolbar { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 6px 16px;
  padding: 0 15px 10px; }
.project-selection-toolbar .el-checkbox { margin-right: 6px; }
.project-star-only { margin-right: 0; }
.project-view-option { display:inline-flex; align-items:center; gap:5px; }
.table-tags { display:flex; align-items:flex-start; flex-wrap:wrap; gap:4px; }
.table-tags :deep(.stage-tag) { padding-inline:5px; }
.table-tags :deep(.stage-tag .el-tag__content) { gap:4px; }
.desktop-ledger :deep(.project-choice-cell .cell) { padding-inline:4px; white-space:nowrap; }
.desktop-ledger .project-list-meta { white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.project-star-toggle :deep(.el-icon) { font-size: 16px; }
.project-star-toggle[aria-pressed='true'] { --el-button-text-color: #976000; }
.mobile-project-heading { display:grid; align-items:center; gap:8px; }
.mobile-project-selectable { grid-template-columns:auto minmax(0,1fr) auto; }
.mobile-project-heading .el-checkbox { margin-right:0; }
.mobile-project-stage { margin-block:5px; }
.mobile-record-summary { display:grid; gap:2px; margin-top:6px; }
.mobile-record-name { display:flex; align-items:baseline; flex-wrap:wrap; gap:3px 8px; }
.mobile-projects :deep(.project-row-actions) { justify-content:flex-start; }
.legacy-ledger > li { display:grid; gap:4px; }
@media (max-width: 690px) {
  .project-stage-stats { grid-template-columns:repeat(auto-fit,minmax(90px,1fr)); gap:7px; }
  .project-stage-stat.el-button { min-height:62px; padding:8px 9px; }
  .project-selection-toolbar { padding-inline: 11px; }
}
</style>
