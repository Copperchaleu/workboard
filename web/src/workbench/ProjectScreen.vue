<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { ElCard } from 'element-plus';
import { api, changed, confirmAction, fail, revision } from './client';
import { collectionRecordLabels, editableProgress, labels, projectContactFields, projectHref, projectInstitutionFields, projectPriorityTypes, recordTitle, type Activity, type MatterKind, type Page, type Project, type ProjectDetail, type RecordItem, type Tab } from './types';
import FinancePane from './FinancePane.vue';
import MatterProgressPane from './MatterProgressPane.vue';
import ProgressForm from './ProgressForm.vue';
import ProjectEditor from './ProjectEditor.vue';
import ProjectFilesPane from './ProjectFilesPane.vue';
import ProjectTimeline from './ProjectTimeline.vue';
import RecordEditor from './RecordEditor.vue';
import RecordPane from './RecordPane.vue';
import StageEditor from './StageEditor.vue';

const props = defineProps<{id:number; tab:Tab; from:Page; recordId?:number; action?:string; fileQuery?:string}>();
const project = ref<ProjectDetail>();
const loading = ref(false);
const error = ref('');
const stageOpen = ref(false);
const editOpen = ref(false);
const recordOpen = ref(false);
const progressOpen = ref(false);
const recordType = ref<'contract'|'archive'>('contract');
const recordEdit = ref<RecordItem>();
const progressType = ref<'general'|MatterKind>('general');
const progressEdit = ref<Activity>();
const progressTitle = computed(() => {
  if (progressType.value === 'collection') {
    return progressEdit.value ? collectionRecordLabels.editTitle : collectionRecordLabels.createTitle;
  }
  if (progressEdit.value) return '编辑进展';
  return progressType.value === 'litigation' ? '记录案件进展' : '更新进展';
});
const [liaison, liaisonContact, ...counterpartyContacts] = projectContactFields;
const contactFields = [
  {key:'company', label:'对方单位'},
  ...counterpartyContacts,
  ...projectInstitutionFields,
] as const;
const records = computed(() => project.value?.records.filter(row => row.kind === props.tab) ?? []);
const selected = computed(() => records.value.find(row => row.id === props.recordId) ?? records.value[0]);
const collectionProgress = computed(() => project.value?.timeline.filter(item =>
  item.record_kind === 'collection' && editableProgress(item) && (item.note || item.category || item.promise_date)) ?? []);
const litigationProgress = computed(() => project.value?.timeline.filter(item =>
  item.record_kind === 'litigation' && editableProgress(item)) ?? []);
const tabs: { id: Tab; label: string }[] = [
  { id: 'overview', label: '总览' },
  ...(['contract', 'collection', 'litigation', 'archive'] as const).map(id => ({ id, label: labels[id] })),
];
const signingChecklist = computed(() => project.value?.records.filter(row => row.kind === 'contract' && row.version_status === 'signed') ?? []);
let handledAction = '';

watch(() => [props.id, revision.value], (_value, _before, cleanup) => {
  const controller = new AbortController();
  cleanup(() => controller.abort());
  void load(controller.signal);
}, {immediate:true});
watch(() => [props.id,props.tab,props.action,props.recordId,project.value?.id], () => {
  if (!props.action || project.value?.id !== props.id) { if (!props.action) handledAction=''; return; }
  const key = [props.id,props.tab,props.action,props.recordId].join('/');
  if (handledAction === key) return;
  handledAction = key;
  if (props.action === 'progress' && props.tab !== 'overview') {
    beginProgress(props.tab === 'collection' || props.tab === 'litigation' ? props.tab : 'general');
  }
}, {immediate:true});

async function load(signal?:AbortSignal) {
  error.value = '';
  loading.value = true;
  try { project.value = await api<ProjectDetail>(`/projects/${props.id}`,{signal}); }
  catch (reason) { if (!signal?.aborted) error.value = reason instanceof Error ? reason.message : String(reason); }
  finally { if (!signal?.aborted) loading.value=false; }
}
function href(tab:Tab, id?:number) { return projectHref(props.id,tab,props.from,id); }
function newRecord(kind:'contract'|'archive') {
  recordType.value=kind; recordEdit.value=undefined; recordOpen.value=true;
}
function editRecord(record:RecordItem) {
  if (record.kind !== 'contract' && record.kind !== 'archive') return;
  recordType.value=record.kind; recordEdit.value=record; recordOpen.value=true;
}
function afterRecord(record:RecordItem) { window.location.hash=href(record.kind,record.id); void load(); }
function beginProgress(type:'general'|MatterKind, activity?:Activity) {
  progressType.value=type; progressEdit.value=activity; progressOpen.value=true;
}
function saveProject(_value:Project) { void load(); }
async function setArchive(archived:boolean) {
  if (!await confirmAction(archived ? '确认本项目的合同、函件、回款凭证及案件材料已核对归档？' : '将此项目重新标记为待归档？')) return;
  try { await api(`/projects/${props.id}/archive`,{method:'PUT',data:{archived}}); await changed(); }
  catch (reason) { fail(reason); }
}
</script>

<template>
  <article class="page project-page" v-loading="loading && !project">
    <a class="back-link" :href="`#${from}`">‹ 返回{{ labels[from] }}</a>
    <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
    <template v-if="project && project.id === id">
      <div class="page-heading project-heading">
        <h1>{{ project.title }}</h1>
        <el-tag class="project-stage-tag" :type="project.current_stage ? 'primary' : 'info'" effect="light" round>
          {{ project.current_stage?.name || '待设置' }}
        </el-tag>
      </div>
      <section aria-labelledby="project-info-heading">
        <ElCard class="project-info-card" shadow="never">
          <template #header>
            <div class="panel-title">
              <h2 id="project-info-heading">项目信息</h2>
              <el-button size="small" @click="editOpen=true">编辑项目</el-button>
            </div>
          </template>
          <dl class="project-info-fields" aria-label="项目资料">
            <div><dt>所属主体</dt><dd>{{ project.subject || '—' }}</dd></div>
            <div><dt>项目编号</dt><dd>{{ project.project_number || '—' }}</dd></div>
            <div><dt>合同金额</dt><dd>{{ project.contract_amount ? project.contract_amount + ' 万元' : '—' }}</dd></div>
            <div><dt>回款金额</dt><dd>{{ project.received_amount ? project.received_amount + ' 万元' : '—' }}</dd></div>
            <div><dt>{{ liaison.label }}</dt><dd>{{ project[liaison.key] || '—' }}</dd></div>
            <div><dt>{{ liaisonContact.label }}</dt><dd class="wrap-text">{{ project[liaisonContact.key] || '—' }}</dd></div>
            <div><dt>优先级</dt><dd>
              <el-tag v-if="project.priority" size="small" effect="light" :type="projectPriorityTypes[project.priority]">{{ project.priority }}</el-tag>
              <template v-else>—</template>
            </dd></div>
          </dl>
          <dl class="project-contact-fields" aria-label="联系方式">
            <div v-for="{key,label} in contactFields" :key="key">
              <dt>{{ label }}</dt><dd class="wrap-text">{{ project[key] || '—' }}</dd>
            </div>
          </dl>
          <dl class="project-note-field">
            <div><dt>项目备注</dt><dd class="wrap-text">{{ project.note || '—' }}</dd></div>
          </dl>
        </ElCard>
      </section>
      <section class="panel overview-strip">
        <div><div class="summary-label">当前阶段</div><p class="summary-value wrap-text">{{ project.current_stage?.name || '待设置' }}</p>
          <el-button link type="primary" @click="stageOpen=true">调整阶段</el-button></div>
        <div><div class="summary-label">最近进展</div><p class="summary-value clamp">{{ project.latest_activity?.note || project.latest_activity?.title || project.latest_milestone?.title || '暂无进展' }}</p>
          <time class="muted">{{ project.latest_activity?.date || project.latest_milestone?.date || '—' }}</time></div>
        <div><div class="summary-label">下一步</div><p class="summary-value clamp">{{ project.next_todo?.title || (project.next_hearing ? '开庭或仲裁' : '暂无安排') }}</p>
          <time class="muted">{{ project.next_todo?.due_date || project.next_hearing?.date || '—' }}</time></div>
      </section>
      <nav class="detail-tabs" aria-label="项目详情栏目"><a v-for="item in tabs" :key="item.id" :href="href(item.id)" :aria-current="item.id === tab ? 'page' : undefined">{{ item.label }}</a></nav>
      <div v-if="tab === 'overview'" class="stack">
        <ProjectTimeline :key="project.id" :project="project" :from="from" :open-progress="action === 'progress'" />
        <div class="detail-grid">
          <section class="panel stack"><h2>办理事项</h2><ul class="line-list">
            <li v-for="item in tabs.slice(1)" :key="item.id"><a :href="href(item.id)">{{ item.label }}</a>
              <span v-if="item.id === 'collection'" class="muted">{{ collectionProgress.length }} 条记录</span>
              <span v-else-if="item.id === 'litigation'" class="muted">{{ litigationProgress.length }} 条进展</span>
              <span v-else class="muted">{{ project.records.filter(row => row.kind === item.id).length }} 条</span></li>
            <li><a :href="`#todos?project=${project.id}`">项目待办</a><span v-if="project.next_todo" class="muted">{{ project.next_todo.due_date || '待处理' }}</span></li>
          </ul></section>
          <section v-if="project.legacy_plans?.length" class="panel stack"><h2>历史计划</h2><ul class="line-list"><li v-for="plan in project.legacy_plans" :key="plan.id"><span>{{ plan.title }}</span><span class="muted">{{ plan.completed_date || plan.planned_date || '—' }}</span></li></ul></section>
        </div>
      </div>
      <div v-else-if="tab === 'collection'" class="stack">
        <section class="panel"><FinancePane :project="project" :record-id="selected?.id" /></section>
        <MatterProgressPane :project="project" kind="collection" :entries="collectionProgress" @record="beginProgress('collection', $event)" />
        <ProjectFilesPane :project-id="project.id" kind="collection" :file-query="fileQuery" />
      </div>
      <div v-else-if="tab === 'litigation'" class="stack">
        <MatterProgressPane :project="project" kind="litigation" :entries="litigationProgress" @record="beginProgress('litigation', $event)" />
        <ProjectFilesPane :project-id="project.id" kind="litigation" :file-query="fileQuery" />
      </div>
      <div v-else class="stack">
        <section v-if="tab === 'archive'" class="panel stack">
          <div class="panel-title"><h2>归档核对</h2><div class="actions">
            <el-tag v-if="project.archived_at" type="success" effect="plain">已归档 · {{ project.archived_at.slice(0,10) }}</el-tag>
            <el-button v-if="project.archived_at" size="small" @click="setArchive(false)">重新打开归档</el-button>
            <el-button v-else size="small" :disabled="!records.length" @click="setArchive(true)">确认项目已归档</el-button>
          </div></div>
          <ul v-if="signingChecklist.length" class="line-list"><li v-for="item in signingChecklist" :key="item.id">
            <a :href="href('contract',item.id)">{{ [recordTitle(item),item.contract_number].filter(Boolean).join(' · ') }}</a>
            <el-tag :type="item.archive_count ? 'success' : 'warning'" effect="plain" size="small">{{ item.archive_count ? '已关联档案' : '签署件待归档' }}</el-tag>
          </li></ul>
          <p class="muted">结项前核对签署合同、往来函件、回款凭证和案件材料。</p>
        </section>
        <section class="panel stack">
          <div class="panel-title"><h2>{{ tab === 'archive' ? '项目档案' : '项目合同' }}</h2>
            <el-button type="primary" @click="newRecord(tab)">{{ tab === 'archive' ? '新增档案' : '新增合同' }}</el-button></div>
          <nav v-if="records.length > 1" class="record-switch" aria-label="选择业务记录">
            <a v-for="row in records" :key="row.id" :href="href(row.kind,row.id)" :aria-current="selected?.id === row.id ? 'page' : undefined">{{ recordTitle(row) }}<span v-if="row.contract_number"> · {{ row.contract_number }}</span></a>
          </nav>
          <RecordPane v-if="selected" :record-id="selected.id" :project="project" :file-query="fileQuery"
            :files-only="tab === 'contract'" @edit="editRecord" @remove="load()" />
          <el-empty v-else :description="`暂无${labels[tab]}`" :image-size="66" />
        </section>
      </div>
      <ProjectEditor v-model="editOpen" :project="project" @saved="saveProject" />
      <StageEditor v-model="stageOpen" :project="project" />
      <RecordEditor v-model="recordOpen" :kind="recordType" :record="recordEdit" :project="project" @saved="afterRecord" />
      <el-drawer v-model="progressOpen" :title="progressTitle"
        size="min(100%, 600px)" destroy-on-close :close-on-click-modal="false">
        <ProgressForm :project="project" :context="progressType" :activity="progressEdit" @saved="progressOpen=false" />
      </el-drawer>
    </template>
  </article>
</template>

<style scoped>
.project-heading {
  justify-content: flex-start;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 10px;
}
.project-heading h1 { min-width: 0; }
.project-stage-tag {
  max-width: 100%;
  min-height: 24px;
  height: auto;
  padding-block: 3px;
  line-height: 1.4;
  white-space: normal;
  overflow-wrap: anywhere;
}
.project-info-card {
  --el-card-padding: 14px;
  --el-card-border-radius: 12px;
  --el-card-border-color: var(--stroke);
}
.project-info-card :deep(.el-card__header) { padding-block: 11px; }
.project-info-fields, .project-contact-fields {
  display: grid;
  align-items: start;
  gap: 8px 14px;
}
.project-info-fields {
  grid-template-columns: repeat(5, minmax(0, 1fr)) minmax(0, 1.65fr) minmax(0, 1fr);
}
.project-contact-fields {
  grid-template-columns: repeat(2, minmax(0, 1.1fr) minmax(0, 1fr) minmax(0, 1.45fr));
}
.project-contact-fields, .project-note-field {
  margin-top: 9px;
  padding-top: 9px;
  border-top: 1px solid var(--stroke);
}
.project-info-card dl > div {
  display: flex;
  align-items: baseline;
  gap: 6px;
  min-width: 0;
}
.project-info-card dt {
  color: var(--subtle);
  font-size: 13px;
  font-weight: 700;
  flex: none;
  white-space: nowrap;
}
.project-info-card dd {
  min-width: 0;
  overflow-wrap: anywhere;
}

@media (max-width: 1160px) {
  .project-info-fields { grid-template-columns: repeat(4, minmax(0, 1fr)); }
  .project-contact-fields { grid-template-columns: repeat(3, minmax(0, 1fr)); }
}
@media (max-width: 690px) {
  .project-info-fields, .project-contact-fields {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .project-info-fields > div, .project-contact-fields > div { display: block; }
}
</style>
