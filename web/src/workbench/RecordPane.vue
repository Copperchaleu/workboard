<script setup lang="ts">
import { FolderOpened, Refresh, Search, Upload } from '@element-plus/icons-vue';
import FileSummary from './FileSummary.vue';
import { computed, reactive, ref, watch } from 'vue';
import { droppedAttachments, selectedFiles, type Attachment } from '../attachments';
import { api, changed, confirmAction, fail, newKey, openFile, revision, today, upload } from './client';
import { recordLiaisonNames } from './record-liaison';
import { recordTitle, type Project, type RecordItem } from './types';
import TextField from './TextField.vue';
import ContactDial from './ContactDial.vue';

interface Version {id:number; number:number; title:string; note:string; date:string; status:'draft'|'approved'|'signed'; file_name:string|null}
const versionLabels = {draft:'送审稿', approved:'审核定稿', signed:'签署件'};
const props = defineProps<{recordId:number; project?:Project; fileQuery?:string; filesOnly?:boolean}>();
const emit = defineEmits<{edit:[record:RecordItem]; remove:[]; associate:[record:RecordItem]}>();
const record = ref<RecordItem>();
const versions = ref<Version[]>([]);
const linked = ref<RecordItem[]>([]);
const fetching = ref(false);
const issue = ref('');
const busy = ref(false);
const versionOpen = ref(false);
const versionEdit = ref<number>();
const fileQuery = ref('');
const linkOpen = ref(false);
const archiveId = ref<number>();
const relocateOpen = ref(false);
const relocatePath = ref('');
const versionDraft = reactive({title:'', note:'', date:today(), file_id:null as number|null, status:'draft' as Version['status']});
let versionRequest = newKey();
const matter = computed(() => record.value?.kind === 'collection' || record.value?.kind === 'litigation');
const historicalCase = computed(() => record.value?.kind === 'litigation');
const contractDetails = computed(() => record.value?.kind === 'contract' && !props.filesOnly);
const liaisonNames = computed(() => recordLiaisonNames(record.value));
const files = computed(() => {
  const q = fileQuery.value.trim().toLocaleLowerCase();
  return (record.value?.files ?? []).filter(file => !q || file.relative_path.toLocaleLowerCase().includes(q));
});
watch(() => props.fileQuery, (value) => { fileQuery.value = value ?? ''; }, {immediate:true});
watch(() => [props.recordId,props.filesOnly,revision.value], (_next, _old, onCleanup) => {
  const controller = new AbortController();
  onCleanup(() => controller.abort());
  void refresh(controller.signal);
}, {immediate:true});

async function refresh(signal?:AbortSignal) {
  fetching.value = true;
  issue.value = '';
  try {
    const id = props.recordId;
    const item = await api<RecordItem>(`/records/${id}`, {signal});
    if (signal?.aborted || id !== props.recordId) return;
    record.value = item;
    if (contractDetails.value) {
      const [nextVersions, nextLinks] = await Promise.all([
        api<Version[]>(`/records/${id}/versions`, {signal}), api<RecordItem[]>(`/records/${id}/archives`, {signal}),
      ]);
      if (!signal?.aborted && id === props.recordId) { versions.value = nextVersions; linked.value = nextLinks; }
    }
  } catch (reason) { if (!signal?.aborted) issue.value = reason instanceof Error ? reason.message : String(reason); }
  finally { if (!signal?.aborted) fetching.value = false; }
}
async function copy(items:Attachment[]) {
  if (!items.length || busy.value) return;
  busy.value = true;
  try { await upload(props.recordId,items); }
  catch (reason) { fail(reason); }
  finally { busy.value = false; await refresh(); }
}
function choose(event:Event) {
  const input = event.target as HTMLInputElement;
  void copy(selectedFiles(Array.from(input.files ?? [])));
  input.value = '';
}
async function drop(event:DragEvent) {
  if (!event.dataTransfer) return;
  try { await copy(await droppedAttachments(event.dataTransfer)); } catch (reason) { fail(reason); }
}
function createVersion() {
  versionEdit.value=undefined;
  versionRequest = newKey();
  Object.assign(versionDraft,{title:'',note:'',date:today(),file_id:null,status:'draft'});
  versionOpen.value = true;
}
function editVersion(version:Version) {
  versionEdit.value=version.id;
  Object.assign(versionDraft,{title:version.title,note:version.note,date:version.date,file_id:null,status:version.status});
  versionOpen.value=true;
}
async function saveVersion() {
  if (busy.value) return;
  busy.value = true;
  try {
    const {file_id,...fields}=versionDraft;
    const data={...fields,title:fields.title.trim() || versionLabels[fields.status],date:fields.date || ''};
    if (versionEdit.value) await api(`/records/${props.recordId}/versions/${versionEdit.value}`,{method:'PUT',data});
    else await api(`/records/${props.recordId}/versions`,{data:{...data,file_id,request_id:versionRequest}});
    versionOpen.value = false;
    await changed();
  } catch (reason) { fail(reason); }
  finally { busy.value = false; }
}
async function deleteVersion(version:Version) {
  if (!await confirmAction('删除这条审核版本？已存入的原件会保留。')) return;
  try { await api(`/records/${props.recordId}/versions/${version.id}`,{method:'DELETE'}); await changed(); }
  catch (reason) { fail(reason); }
}
async function openVersion(version:Version) {
  try { await api(`/records/${props.recordId}/versions/${version.id}/open`,{data:{}}); }
  catch (reason) { fail(reason); }
}
async function archiveLink(id:number, attach:boolean) {
  try { await api(`/records/${props.recordId}/archives/${id}`,{method:attach ? 'PUT' : 'DELETE'}); linkOpen.value=false; await changed(); }
  catch (reason) { fail(reason); }
}
async function pickFolder() {
  try { const result = await api<{path:string|null}>('/pick-directory',{data:{}}); if (result.path) relocatePath.value=result.path; }
  catch (reason) { fail(reason); }
}
async function relocate() {
  if (!relocatePath.value.trim() || busy.value) return;
  busy.value = true;
  try { await api(`/records/${props.recordId}/relocate`,{data:{path:relocatePath.value.trim()}}); relocateOpen.value=false; await refresh(); }
  catch (reason) { fail(reason); }
  finally { busy.value = false; }
}
async function remove() {
  if (!await confirmAction('删除这条台账记录？已经存放的本地原件会保留。')) return;
  try { await api(`/records/${props.recordId}`,{method:'DELETE'}); emit('remove'); await changed(); }
  catch (reason) { fail(reason); }
}
async function deleteEvent(eventId:number) {
  if (!await confirmAction('删除这条进展？')) return;
  try { await api(`/records/${props.recordId}/events/${eventId}`,{method:'DELETE'}); await changed(); }
  catch (reason) { fail(reason); }
}
</script>

<template>
  <div class="record-pane stack" v-loading="fetching">
    <el-alert v-if="issue" :title="issue" type="error" :closable="false" show-icon />
    <template v-if="record && record.id === recordId">
      <div class="panel-title">
        <div><h3>{{ recordTitle(record) }}</h3><p class="muted">{{ [record.subject,record.company,record.contract_number].filter(Boolean).join(' · ') }}</p></div>
        <div v-if="!filesOnly" class="actions">
          <el-button v-if="!project && !record.linked_to_deleted_project" @click="emit('associate', record)">关联项目</el-button>
          <el-button v-if="!historicalCase" @click="emit('edit',record)">编辑登记</el-button>
        </div>
      </div>
      <dl class="record-facts" v-if="!filesOnly && (record.date || record.contract_type || record.amount || record.court_name || record.case_number || record.hearing_date || record.client_name || record.client_contact || liaisonNames.length || record.sales_contact || record.court_contact_name || record.court_contact || record.parent_contract_id)">
        <div v-if="record.date"><dt>登记日期</dt><dd>{{ record.date }}</dd></div>
        <div v-if="record.contract_type"><dt>合同类型</dt><dd>{{ record.contract_type }}</dd></div>
        <div v-if="record.parent_contract_id"><dt>关联原合同</dt><dd><a :href="`#contract/${record.parent_contract_id}`">{{ recordTitle(project?.records.find(row => row.id === record?.parent_contract_id) ?? {}) }}</a></dd></div>
        <div v-if="record.amount"><dt>合同金额</dt><dd>{{ record.amount }} 万元</dd></div>
        <div v-if="record.court_name"><dt>法院或仲裁机构</dt><dd>{{ record.court_name }}</dd></div>
        <div v-if="record.case_number"><dt>案号</dt><dd>{{ record.case_number }}</dd></div>
        <div v-if="record.hearing_date"><dt>开庭或仲裁日期</dt><dd>{{ record.hearing_date }}</dd></div>
        <div v-if="record.client_name || record.client_contact"><dt>客户联系人</dt><dd>{{ [record.client_name,record.client_contact].filter(Boolean).join(' · ') }} <ContactDial v-if="record.client_contact" :value="record.client_contact" label="客户联系方式" /></dd></div>
        <div v-if="liaisonNames.length"><dt>对接人</dt><dd>{{ liaisonNames.join(' · ') }}</dd></div>
        <div v-if="record.sales_contact"><dt>对接人联系方式</dt><dd>{{ record.sales_contact }} <ContactDial :value="record.sales_contact" label="对接人联系方式" /></dd></div>
        <div v-if="record.court_contact_name || record.court_contact"><dt>机构联系人</dt><dd>{{ [record.court_contact_name,record.court_contact].filter(Boolean).join(' · ') }} <ContactDial v-if="record.court_contact" :value="record.court_contact" label="机构联系方式" /></dd></div>
      </dl>
      <section v-if="contractDetails" class="stack">
        <div class="panel-title"><h3>审核版本</h3><el-button size="small" type="primary" @click="createVersion">新增版本</el-button></div>
        <el-table :data="versions" empty-text="还没有审核版本" size="small">
          <el-table-column label="版本" min-width="170"><template #default="{row}"><strong>V{{ row.number }} · {{ row.title }}</strong><p class="muted wrap-text" v-if="row.note">{{ row.note }}</p></template></el-table-column>
          <el-table-column prop="date" label="日期" width="110" />
          <el-table-column label="状态" width="110"><template #default="{row}"><el-tag effect="plain" :type="row.status === 'signed' ? 'success' : 'info'">{{ versionLabels[row.status as Version['status']] }}</el-tag></template></el-table-column>
          <el-table-column label="文件" min-width="145"><template #default="{row}"><el-button v-if="row.file_name" link type="primary" @click="openVersion(row as Version)">{{ row.file_name }}</el-button><span v-else class="muted">—</span></template></el-table-column>
          <el-table-column label="操作" width="110"><template #default="{row}"><el-button link type="primary" @click="editVersion(row as Version)">编辑</el-button><el-button link type="danger" @click="deleteVersion(row as Version)">删除</el-button></template></el-table-column>
        </el-table>
        <div class="panel-title"><h3>关联档案</h3><el-button size="small" @click="linkOpen=true">关联已有档案</el-button></div>
        <ul v-if="linked.length" class="line-list"><li v-for="item in linked" :key="item.id"><a :href="`#archive/${item.id}`">{{ recordTitle(item) }} <span class="muted">{{ item.contract_number }}</span></a>
          <el-button link type="danger" @click="archiveLink(item.id,false)">解除关联</el-button></li></ul>
        <p v-else class="muted">暂无关联档案</p>
      </section>
      <section v-if="!filesOnly && matter" class="stack">
        <div class="panel-title"><h3>进展记录</h3></div>
        <ol v-if="record.timeline?.length" class="activity-list">
          <li v-for="item in record.timeline" :key="item.id"><time :datetime="item.event_date">{{ item.event_date }}</time>
            <div><el-tag v-if="item.category" size="small" type="info" effect="plain">{{ item.category }}</el-tag>
              <p class="wrap-text">{{ item.note || '到账登记' }}</p><p class="muted" v-if="item.payment">到账 {{ item.payment }} 万元</p>
              <p class="muted" v-if="item.promise_date">承诺 {{ item.promise_date }}</p>
              <p class="muted" v-if="item.appointment_date">庭期 {{ item.appointment_date }}</p>
              <div v-if="record.kind !== 'litigation' && item.attachments?.length" class="actions"><el-button v-for="file in item.attachments" :key="file.id" link type="primary" :disabled="!file.available" @click="openFile(recordId,file.id)">{{ file.name }}</el-button></div></div>
            <div v-if="!historicalCase" class="actions"><el-button link type="danger" @click="deleteEvent(item.id)">删除</el-button></div>
          </li>
        </ol>
        <p v-else class="muted">尚未记录进展</p>
      </section>
      <section class="stack">
        <div class="panel-title"><h3>本地文件</h3><div class="actions">
          <el-button size="small" :icon="FolderOpened" :disabled="!record.available" @click="openFile(recordId)">打开文件夹</el-button>
          <el-button size="small" @click="relocatePath=record.path || ''; relocateOpen=true">重新定位</el-button>
          <el-button size="small" :icon="Refresh" @click="refresh()">刷新文件</el-button>
        </div></div>
        <div v-if="record.path" class="file-path">{{ record.path }}</div>
        <el-alert v-if="record.issue" :title="record.issue" type="warning" :closable="false" />
        <div v-if="!historicalCase" class="drop-zone" @dragover.prevent @drop.prevent.stop="drop">
          <label class="file-choice" :class="{disabled:busy || !record.available}"><el-icon aria-hidden="true"><Upload /></el-icon>选择文件<input type="file" multiple :disabled="busy || !record.available" @change="choose" /></label>
          <span class="muted">或将文件、文件夹拖到此处</span>
        </div>
        <TextField v-if="record.files?.length" v-model="fileQuery" label="搜索文件" placeholder="在此目录搜索文件" :choices="record.files.map(file => file.name)">
          <template #prefix><el-icon><Search /></el-icon></template>
        </TextField>
        <ul v-if="files.length" class="line-list"><li v-for="file in files" :key="file.id"><FileSummary :file="file" :unavailable="!file.available" />
          <el-button link type="primary" :disabled="!file.available" @click="openFile(recordId,file.id)">打开</el-button></li></ul>
        <p v-else class="muted">{{ fileQuery ? '没有匹配文件' : '目录内暂无文件' }}</p>
      </section>
      <div v-if="!filesOnly && !historicalCase" class="record-footer"><el-button link type="danger" @click="remove">删除台账记录</el-button></div>
    </template>
    <el-dialog v-if="contractDetails" v-model="versionOpen" :title="versionEdit ? '编辑审核版本' : '新增审核版本'" width="min(94vw, 590px)">
      <el-form label-position="top" class="form-grid" @submit.prevent="saveVersion">
        <el-form-item label="版本说明"><TextField v-model="versionDraft.title" label="版本说明" /></el-form-item>
        <el-form-item label="状态"><el-select v-model="versionDraft.status" aria-label="版本状态" class="field-control"><el-option v-for="(label,key) in versionLabels" :key="key" :value="key" :label="label" /></el-select></el-form-item>
        <el-form-item label="审核日期"><el-date-picker v-model="versionDraft.date" value-format="YYYY-MM-DD" class="field-control" /></el-form-item>
        <el-form-item v-if="!versionEdit" label="本地原件"><el-select v-model="versionDraft.file_id" clearable filterable placeholder="选择已存入本项目的文件" aria-label="审核版本原件" class="field-control">
          <el-option v-for="file in record?.files?.filter(value => value.available)" :key="file.id" :value="file.id" :label="file.relative_path" />
        </el-select></el-form-item>
        <el-form-item label="审核意见" class="span-all"><el-input v-model="versionDraft.note" type="textarea" :rows="4" /></el-form-item>
      </el-form>
      <template #footer><el-button @click="versionOpen=false">取消</el-button><el-button type="primary" :loading="busy" @click="saveVersion">保存版本</el-button></template>
    </el-dialog>
    <el-dialog v-if="contractDetails" v-model="linkOpen" title="关联档案" width="min(94vw, 540px)">
      <el-select v-model="archiveId" filterable class="field-control" placeholder="选择本项目的档案" aria-label="项目档案">
        <el-option v-for="item in project?.records.filter(row => row.kind === 'archive' && !linked.some(link => link.id === row.id))" :key="item.id" :value="item.id" :label="[recordTitle(item),item.contract_number].filter(Boolean).join(' · ')" />
      </el-select>
      <template #footer><el-button @click="linkOpen=false">取消</el-button><el-button type="primary" :disabled="!archiveId" @click="archiveId && archiveLink(archiveId,true)">关联档案</el-button></template>
    </el-dialog>
    <el-dialog v-model="relocateOpen" title="重新定位文件夹" width="min(94vw, 600px)">
      <div class="actions"><TextField v-model="relocatePath" label="目录绝对路径" /><el-button @click="pickFolder">选择文件夹</el-button></div>
      <template #footer><el-button @click="relocateOpen=false">取消</el-button><el-button type="primary" :loading="busy" :disabled="!relocatePath.trim()" @click="relocate">确认路径</el-button></template>
    </el-dialog>
  </div>
</template>
