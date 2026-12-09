<script setup lang="ts">
import { computed, reactive, ref } from 'vue';
import { FolderOpened, Upload, UploadFilled } from '@element-plus/icons-vue';
import type { UploadRequestOptions } from 'element-plus';
import { ElMessage, ElUpload } from 'element-plus';
import { api, fail, newKey } from './client';
import RegistryChangeFields from './RegistryChangeFields.vue';
import TextField from './TextField.vue';
import { emptyChange, evidenceOptions, filesPath, openVersionPath, stamp, type RegistryFile, type RegistryVersion } from './registry';

const props = defineProps<{ companyId:number; files:RegistryFile[]; readonly?:boolean }>();
const emit = defineEmits<{changed:[]}>();
const category=ref('');
const keyword=ref('');
const showArchived=ref(false);
const uploading=ref(0);
const saving=ref(false);
const editing=ref<RegistryFile>();
const archiveMode=ref<boolean>();
const editorOpen=ref(false);
const editForm=reactive({title:'',category:'',note:''});
const change=ref(emptyChange());
const versionInput=ref<HTMLInputElement>();
const versionTarget=ref<RegistryFile>();
let queue=Promise.resolve();
const categories=computed(() => ['营业执照','公司章程','决议','变更材料','资质证照','其他',...props.files.map(file=>file.category)]);
const visible=computed(() => {
  const search=keyword.value.trim().toLocaleLowerCase();
  return props.files.filter(file => (showArchived.value || !file.archived) && (
    !search || [file.title,file.category,...file.versions.map(version=>version.filename)].some(value=>value?.toLocaleLowerCase().includes(search))));
});

function upload(blob:File, target?:RegistryFile) {
  const company=props.companyId;
  const path=filesPath(company) + (target ? '/'+target.id+'/versions' : '?category='+encodeURIComponent(category.value.trim()));
  const requestId=newKey();
  uploading.value++;
  const transfer=queue.then(async () => {
    try {
      await api(path,{raw:blob,headers:{'Content-Type':'application/octet-stream',
        'X-Workboard-Filename':encodeURIComponent(blob.name),'X-Workboard-Request-Id':requestId}});
      ElMessage.success(target ? '已留存新版本' : '已保存公司文件');
      emit('changed');
    } catch (reason) { fail(reason); }
    finally { uploading.value--; }
  });
  queue=transfer;
  return transfer;
}
function newUpload(option:UploadRequestOptions) { return upload(option.file); }
function pickVersion(file:RegistryFile) {
  versionTarget.value=file;
  versionInput.value?.click();
}
function addVersion(event:Event) {
  const input=event.target as HTMLInputElement;
  const file=input.files?.[0];
  if (file && versionTarget.value) void upload(file,versionTarget.value);
  input.value='';
  versionTarget.value=undefined;
}
async function openFile(file:RegistryFile, version:RegistryVersion) {
  try { await api(openVersionPath(props.companyId,file.id,version.id),{data:{}}); }
  catch (reason) { fail(reason); }
}
async function folder() {
  try { await api(filesPath(props.companyId)+'/open-folder',{data:{}}); }
  catch (reason) { fail(reason); }
}
function edit(file:RegistryFile, archived?:boolean) {
  editing.value=file;
  archiveMode.value=archived;
  Object.assign(editForm,{title:file.title,category:file.category ?? '',note:file.note ?? ''});
  change.value=emptyChange();
  editorOpen.value=true;
}
async function save() {
  const file=editing.value;
  if (!file || saving.value || !editForm.title.trim()) return;
  saving.value=true;
  try {
    const fields=archiveMode.value===undefined ? {...editForm,title:editForm.title.trim()} : {archived:archiveMode.value};
    await api(filesPath(props.companyId)+'/'+file.id,{method:'PATCH',data:{fields,change:change.value}});
    editorOpen.value=false;
    emit('changed');
  } catch (reason) { fail(reason); }
  finally { saving.value=false; }
}
</script>

<template>
  <section class="stack" aria-label="公司文件">
    <div class="actions archive-toolbar">
      <el-input v-model="keyword" clearable placeholder="搜索档案名、类别或文件名" aria-label="搜索公司文件" />
      <el-checkbox v-model="showArchived">含已归档</el-checkbox>
      <el-button :icon="FolderOpened" @click="folder">打开文件夹</el-button>
    </div>
    <div v-if="!readonly" class="stack">
      <el-form label-position="top" class="archive-category" @submit.prevent>
        <el-form-item label="上传类别"><TextField v-model="category" label="上传类别" placeholder="可选" :choices="categories" :maxlength="200" /></el-form-item>
      </el-form>
      <el-upload drag multiple :show-file-list="false" :http-request="newUpload" class="archive-upload">
        <el-icon><UploadFilled /></el-icon><span>{{ uploading ? '正在上传 '+uploading+' 个文件' : '选择文件或拖入此处' }}</span>
      </el-upload>
      <input ref="versionInput" type="file" hidden @change="addVersion" />
    </div>
    <el-empty v-if="!visible.length" description="暂无匹配的公司文件" :image-size="62" />
    <article v-for="file in visible" :key="file.id" class="archive-file">
      <header class="panel-title">
        <div><strong>{{ file.title }}</strong><p class="muted">{{ [file.category,file.archived?'已归档':'',file.versions.length+' 个版本'].filter(Boolean).join(' · ') }}</p></div>
        <div class="actions">
          <el-button v-if="file.versions[0]" link type="primary" @click="openFile(file,file.versions[0])">打开最新版</el-button>
          <el-button v-if="!readonly && !file.archived" link type="primary" :icon="Upload" @click="pickVersion(file)">上传新版</el-button>
          <el-button v-if="!readonly" link @click="edit(file)">编辑</el-button>
          <el-button v-if="!readonly" link @click="edit(file,!file.archived)">{{ file.archived ? '恢复' : '归档' }}</el-button>
        </div>
      </header>
      <p v-if="file.note" class="muted">{{ file.note }}</p>
      <details v-if="file.versions.length" class="archive-versions">
        <summary>查看文件版本</summary>
        <ul>
          <li v-for="version in file.versions" :key="version.id">
            <span><strong>V{{ version.number }}</strong> {{ version.filename }} <time class="muted">{{ stamp(version.uploaded_at) }}</time></span>
            <el-button link type="primary" :aria-label="'打开版本 '+version.number+' '+version.filename" @click="openFile(file,version)">打开</el-button>
          </li>
        </ul>
      </details>
    </article>
    <el-dialog v-model="editorOpen" :title="archiveMode===undefined ? '编辑公司文件' : archiveMode ? '归档文件' : '恢复文件'"
      width="min(94vw,620px)" append-to-body :close-on-click-modal="false">
      <el-form v-if="editing" class="form-grid" label-position="top" :disabled="saving" @submit.prevent="save">
        <template v-if="archiveMode===undefined">
          <el-form-item label="档案名称" required class="span-all"><TextField v-model="editForm.title" label="档案名称" :maxlength="200" /></el-form-item>
          <el-form-item label="档案类别"><TextField v-model="editForm.category" label="档案类别" :choices="categories" :maxlength="200" /></el-form-item>
          <el-form-item label="文件备注" class="span-all"><el-input v-model="editForm.note" type="textarea" :rows="2" :maxlength="4000" aria-label="文件备注" /></el-form-item>
        </template>
        <strong v-else class="span-all">{{ editing.title }}</strong>
        <RegistryChangeFields v-model="change" :evidence="evidenceOptions(files)" />
      </el-form>
      <template #footer><el-button :disabled="saving" @click="editorOpen=false">取消</el-button>
        <el-button type="primary" :disabled="!editForm.title.trim()" :loading="saving" @click="save">保存</el-button></template>
    </el-dialog>
  </section>
</template>

<style scoped>
.archive-toolbar > .el-input { flex:1 1 180px; }
.archive-toolbar > .el-checkbox { margin:0; }
.archive-category { max-width:380px; }
.archive-category .el-form-item { margin:0; }
.archive-upload :deep(.el-upload-dragger) { padding:16px; display:flex; align-items:center; justify-content:center; gap:8px; color:var(--brand); }
.archive-upload .el-icon { font-size:22px; }
.archive-file { border-top:1px solid var(--stroke); padding-top:10px; overflow-wrap:anywhere; }
.archive-file p { margin:4px 0; }
.archive-versions { margin-top:7px; font-size:.88rem; }
.archive-versions summary { cursor:pointer; color:var(--brand); }
.archive-versions ul { padding:0; margin:6px 0 0; list-style:none; }
.archive-versions li { display:flex; align-items:center; justify-content:space-between; gap:8px; padding:3px 0; }
.archive-versions time { margin-left:7px; }
</style>
