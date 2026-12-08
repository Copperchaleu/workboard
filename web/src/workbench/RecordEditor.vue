<script setup lang="ts">
import { computed, reactive, ref, shallowRef, watch } from 'vue';
import { droppedAttachments, selectedFiles, type Attachment } from '../attachments';
import { api, ApiError, changed, fail, loadSettings, messageOf, newKey, projects, settings, upload } from './client';
import { recordLiaisonFields, recordLiaisonNames } from './record-liaison';
import { labels, type Kind, type Project, type RecordItem } from './types';
import TextField from './TextField.vue';

const open = defineModel<boolean>({required: true});
const props = defineProps<{kind:Exclude<Kind, 'litigation'>; project?:Project; record?:RecordItem}>();
const emit = defineEmits<{saved:[record:RecordItem,projectId:number|null]}>();
const body = reactive({title:'', subject:'', company:'', contract_number:'', contract_type:'', amount:'', date:'', liaisonName:'',
  sales_contact:'', client_name:'', client_contact:'', parent_contract_id:null as number|null});
const projectId = ref<number>();
const targetPath = ref('');
const suffix = ref(false);
const busy = ref(false);
const attachments = ref<Attachment[]>([]);
const newlySaved = shallowRef<RecordItem>();
const fieldsLocked = computed(() => busy.value || Boolean(newlySaved.value));
const matter = computed(() => props.kind === 'collection');
const dateLabel = computed(() => props.kind === 'contract' ? '审核日期' : props.kind === 'archive' ? '合同生效日期' : '立项日期');
const history = computed(() => projects.value.flatMap(project => project.records));
const liaisonChoices = computed(() => history.value.flatMap(recordLiaisonNames));
const linkedProject = computed(() => props.project ?? projects.value.find(item => item.id === projectId.value));
const contractOptions = computed(() => linkedProject.value?.records
  .filter(row => row.kind === 'contract' && row.id !== props.record?.id) ?? []);
const projectRecordFields = {title:'title',subject:'subject',company:'company',amount:'amount',sales:'liaisonName'} as const;
let requestId = newKey();
let projectDefaults: ReturnType<typeof projectFormValues> | undefined;
let attachmentIndex = 0;
let initialLiaisonName: string | undefined;
let initialLiaisonContact: string | undefined;

function projectFormValues(project: Project) {
  return {title:project.title, subject:project.subject, company:project.company,
    amount:project.contract_amount ?? '', liaisonName:project.owner_name};
}

watch(open, (visible) => {
  if (!visible) return;
  const initial = props.record;
  initialLiaisonName = initial ? recordLiaisonNames(initial)[0] ?? '' : undefined;
  initialLiaisonContact = initial ? initial.sales_contact ?? '' : undefined;
  projectId.value = props.project?.id ?? initial?.managed_project?.id;
  projectDefaults = !initial && !matter.value && props.project ? projectFormValues(props.project) : undefined;
  Object.assign(body, {title:initial?.title ?? props.project?.title ?? '', subject:initial?.subject ?? props.project?.subject ?? '',
    company:initial?.company ?? props.project?.company ?? '', contract_number:initial?.contract_number ?? (matter.value ? props.project?.project_number ?? '' : ''),
    contract_type:initial?.contract_type ?? '', amount:initial?.amount ?? projectDefaults?.amount ?? '', date:initial?.date ?? '',
    liaisonName:initialLiaisonName ?? projectDefaults?.liaisonName ?? '',
    sales_contact:initialLiaisonContact ?? '', client_name:initial?.client_name ?? '',
    client_contact:initial?.client_contact ?? '',
    parent_contract_id:initial?.parent_contract_id ?? null});
  attachments.value = [];
  targetPath.value = '';
  suffix.value = false;
  newlySaved.value = undefined;
  attachmentIndex = 0;
  requestId = newKey();
}, {immediate:true});

function useProject() {
  body.parent_contract_id = null;
  targetPath.value = '';
  const project = linkedProject.value;
  projectDefaults = project && !matter.value ? projectFormValues(project) : undefined;
  if (projectDefaults) {
    Object.assign(body, projectDefaults);
    return;
  }
  if (!project) return;
  body.title = project.title;
  body.subject ||= project.subject;
  body.company ||= project.company;
  body.contract_number ||= project.project_number;
}
function editedProjectFields() {
  const defaults = projectDefaults;
  return defaults ? Object.entries(projectRecordFields)
    .filter(([, field]) => body[field].trim() !== defaults[field].trim()).map(([field]) => field) : [];
}
function payload() {
  const {liaisonName, sales_contact, client_name, client_contact, parent_contract_id, ...fields} = body;
  return {...fields, date:fields.date || '', title:fields.title.trim(), subject:fields.subject.trim(), kind:props.kind,
    ...recordLiaisonFields(liaisonName, initialLiaisonName, matter.value),
    ...(matter.value ? {client_name,client_contact} : {}),
    ...(matter.value && sales_contact !== initialLiaisonContact ? {sales_contact} : {}),
    ...(props.kind === 'contract' ? {parent_contract_id:parent_contract_id || null} : {})};
}
async function registerSubject() {
  const name = body.subject.trim();
  if (name && !settings.value?.subjects.some(subject => subject.toLocaleLowerCase() === name.toLocaleLowerCase())) {
    await api('/settings/subjects',{data:{name}});
    await loadSettings();
  }
}
async function preview() {
  if (busy.value || !body.title.trim()) return;
  busy.value = true;
  try {
    await registerSubject();
    const result = await api<{path:string}>('/preview', {data:{...payload(), allow_suffix:suffix.value,
      ...(props.record ? {record_id:props.record.id} : {project_id:projectId.value ?? null, draft_project:true})}});
    targetPath.value = result.path;
  } catch (reason) { fail(reason); }
  finally { busy.value = false; }
}
async function save() {
  if (busy.value || !body.title.trim()) return;
  if (!settings.value?.workspace) { fail(new Error('请先在工作台设置中选择文件存放目录。')); return; }
  busy.value = true;
  try {
    let record = newlySaved.value;
    if (!record) {
      await registerSubject();
      if (!props.record && !projectId.value) {
        const project = await api<Project>('/projects',{data:{title:body.title.trim(), subject:body.subject.trim(), company:body.company.trim(),
          project_number:matter.value ? body.contract_number.trim() : '', owner_name:body.liaisonName.trim(),
          owner_contact:matter.value ? body.sales_contact.trim() : '', request_id:requestId + '-project',
          ...(!matter.value ? {contract_amount:body.amount.trim() || null} : {})}});
        projectId.value = project.id;
        if (!matter.value) projectDefaults = projectFormValues(project);
      }
      record = props.record ? await api<RecordItem>(`/records/${props.record.id}`, {method:'PUT',data:payload()}) :
        await api<RecordItem>('/records', {data:{...payload(), project_id:projectId.value, request_id:requestId,
          allow_suffix:suffix.value, sync_project_fields:editedProjectFields()}});
      newlySaved.value = record;
    }
    const destinationProject = record.managed_project?.id ?? projectId.value;
    for (;attachmentIndex < attachments.value.length;attachmentIndex++) await upload(record.id, [attachments.value[attachmentIndex]]);
    open.value = false;
    emit('saved', record, destinationProject ?? null);
    await changed();
  } catch (reason) {
    if (newlySaved.value && attachmentIndex < attachments.value.length) {
      fail(new Error(`登记已保存。文件上传失败，请重试。${messageOf(reason)}`));
      void changed().catch(() => undefined);
      return;
    }
    if (reason instanceof ApiError && reason.status === 409 && reason.message.includes('目录名称已存在')) suffix.value = true;
    fail(reason);
  } finally { busy.value = false; }
}
async function drop(event: DragEvent) {
  if (busy.value || !event.dataTransfer) return;
  try { attachments.value.push(...await droppedAttachments(event.dataTransfer)); }
  catch (reason) { fail(reason); }
}
function selectFiles(event: Event) {
  const input = event.target as HTMLInputElement;
  attachments.value.push(...selectedFiles(Array.from(input.files ?? [])));
  input.value = '';
}
</script>

<template>
  <el-drawer v-model="open" :title="(record ? '编辑' : '登记') + labels[kind]" size="min(100%, 670px)" :close-on-click-modal="false"
    :close-on-press-escape="!busy" :show-close="!busy">
    <el-form label-position="top" class="form-grid" @submit.prevent="save">
      <el-form-item v-if="!project && !record" label="关联现有项目" class="span-all">
        <el-select v-model="projectId" clearable filterable :disabled="fieldsLocked" placeholder="选择已有项目，或填写下方名称建立项目" aria-label="关联现有项目" class="field-control" @change="useProject">
          <el-option v-for="item in projects" :key="item.id" :value="item.id" :label="[item.title,item.project_number].filter(Boolean).join(' · ')" />
        </el-select>
      </el-form-item>
      <p v-if="!record && !matter && linkedProject" class="muted span-all project-registration-note">保存登记时，修改的项目信息会同步到关联项目。</p>
      <el-form-item label="项目名称" required class="span-all"><TextField v-model="body.title" label="项目名称" :disabled="fieldsLocked" :choices="projects.map(item => item.title)" /></el-form-item>
      <el-form-item label="所属主体"><TextField v-model="body.subject" label="所属主体" :disabled="fieldsLocked" :choices="settings?.subjects" /></el-form-item>
      <el-form-item label="对方单位"><TextField v-model="body.company" label="对方单位" :disabled="fieldsLocked" :choices="projects.map(item => item.company)" /></el-form-item>
      <el-form-item :label="matter ? '项目编号' : '合同编号'"><TextField v-model="body.contract_number" :label="matter ? '项目编号' : '合同编号'" :disabled="fieldsLocked" :choices="history.filter(row => row.kind === kind).map(row => row.contract_number)" /></el-form-item>
      <el-form-item :label="dateLabel"><el-date-picker v-model="body.date" :aria-label="dateLabel" :disabled="fieldsLocked" value-format="YYYY-MM-DD" class="field-control" /></el-form-item>
      <el-form-item v-if="kind === 'contract'" label="合同类型"><TextField v-model="body.contract_type" label="合同类型" :disabled="fieldsLocked" :choices="settings?.contract_types" /></el-form-item>
      <el-form-item v-if="kind === 'contract' && contractOptions.length" label="关联原合同">
        <el-select v-model="body.parent_contract_id" clearable filterable :disabled="fieldsLocked" aria-label="关联原合同" placeholder="补充协议可选择原合同" class="field-control">
          <el-option v-for="item in contractOptions" :key="item.id" :value="item.id" :label="[item.contract_number,item.contract_type,item.title].filter(Boolean).join(' · ')" />
        </el-select>
      </el-form-item>
      <el-form-item label="合同金额（万元）"><el-input v-model="body.amount" inputmode="decimal" aria-label="合同金额（万元）" :disabled="fieldsLocked" /></el-form-item>
      <el-form-item label="对接人"><TextField v-model="body.liaisonName" label="对接人" :disabled="fieldsLocked" :choices="liaisonChoices" /></el-form-item>
      <template v-if="matter">
        <el-form-item label="对接人联系方式"><TextField v-model="body.sales_contact" label="对接人联系方式" :disabled="fieldsLocked" :choices="history.map(row => row.sales_contact)" /></el-form-item>
        <el-form-item label="客户联系人"><TextField v-model="body.client_name" label="客户联系人" :disabled="fieldsLocked" :choices="history.map(row => row.client_name)" /></el-form-item>
        <el-form-item label="客户联系方式"><TextField v-model="body.client_contact" label="客户联系方式" :disabled="fieldsLocked" :choices="history.map(row => row.client_contact)" /></el-form-item>
      </template>
      <div class="drop-zone span-all" @dragover.prevent @drop.prevent.stop="drop">
        <label class="file-choice" :class="{disabled:busy}">选择文件<input type="file" multiple :disabled="busy" @change="selectFiles" /></label>
        <span class="muted">或将文件、文件夹拖到此处</span>
        <ul v-if="attachments.length" class="attachment-list">
          <li v-for="(item,index) in attachments" :key="index"><span>{{ item.name }}</span>
            <el-button v-if="index >= attachmentIndex" link type="danger" :disabled="busy" @click="attachments.splice(index,1)">移除</el-button></li>
        </ul>
      </div>
      <div class="path-preview span-all"><el-button link type="primary" :disabled="fieldsLocked || !body.title.trim()" @click="preview">预览目录</el-button>
        <span v-if="targetPath" class="file-path">{{ targetPath }}</span>
        <el-checkbox v-if="suffix" v-model="suffix" :disabled="fieldsLocked">目录重名时添加序号</el-checkbox></div>
    </el-form>
    <template #footer>
      <el-button :disabled="busy" @click="open = false">取消</el-button>
      <el-button type="primary" :disabled="!body.title.trim()" :loading="busy" @click="save">保存登记</el-button>
    </template>
  </el-drawer>
</template>

<style scoped>
.project-registration-note { margin-bottom: 12px; }
</style>
