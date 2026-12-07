<script setup lang="ts">
import { reactive, ref, watch } from 'vue';
import { api, changed, fail, loadSettings, newKey, projects, settings } from './client';
import { projectContactFields, projectInstitutionFields, projectPriorityTypes, type Project } from './types';
import TextField from './TextField.vue';

const open = defineModel<boolean>({required: true});
const props = defineProps<{project?: Project; initialTitle?: string}>();
const emit = defineEmits<{ saved: [project:Project] }>();
const contactFields = [...projectContactFields, ...projectInstitutionFields];
const fields = reactive({title:'', subject:'', company:'', project_number:'', note:'',
  contract_amount:'', owner_name:'', owner_contact:'', counterparty_contact_name:'', counterparty_contact:'',
  court_name:'', court_contact_name:'', court_contact:'', priority:'' as Project['priority']});
const busy = ref(false);
let requestId = newKey();
watch(open, (visible) => {
  if (!visible) return;
  const project = props.project;
  Object.assign(fields, {title:project?.title ?? props.initialTitle ?? '', subject:project?.subject ?? '',
    company:project?.company ?? '', project_number:project?.project_number ?? '',
    contract_amount:project?.contract_amount ?? '', priority:project?.priority ?? '', note:project?.note ?? ''});
  for (const {key} of contactFields) fields[key] = project?.[key] ?? '';
  requestId = newKey();
}, {immediate:true});

async function save() {
  if (busy.value || !fields.title.trim()) return;
  busy.value = true;
  try {
    const subject = fields.subject.trim();
    if (subject && !settings.value?.subjects.some(name => name.toLocaleLowerCase() === subject.toLocaleLowerCase())) {
      await api('/settings/subjects', {data:{name:subject}});
      await loadSettings();
    }
    const data = {...fields, subject, title:fields.title.trim(), contract_amount:fields.contract_amount.trim() || null};
    const saved = await (props.project
      ? api<Project>(`/projects/${props.project.id}`, {method:'PUT', data})
      : api<Project>('/projects', {data:{...data, request_id:requestId}}));
    open.value = false;
    emit('saved', saved);
    await changed();
  } catch (reason) { fail(reason); }
  finally { busy.value = false; }
}
</script>

<template>
  <el-dialog v-model="open" :title="project ? '编辑项目' : '新建项目'" width="min(94vw, 630px)" :close-on-click-modal="false">
    <el-form label-position="top" class="form-grid" @submit.prevent="save">
      <el-form-item label="项目名称" required class="span-all">
        <TextField v-model="fields.title" label="项目名称" :choices="projects.map(item => item.title)" :maxlength="200" />
      </el-form-item>
      <el-form-item label="所属主体">
        <TextField v-model="fields.subject" label="所属主体" :choices="settings?.subjects" :maxlength="80" />
      </el-form-item>
      <el-form-item label="项目编号">
        <TextField v-model="fields.project_number" label="项目编号" :choices="projects.map(item => item.project_number)" :maxlength="100" />
      </el-form-item>
      <el-form-item label="对方单位">
        <TextField v-model="fields.company" label="对方单位" :choices="projects.map(item => item.company)" :maxlength="200" />
      </el-form-item>
      <el-form-item label="合同金额（万元）">
        <el-input v-model="fields.contract_amount" inputmode="decimal" aria-label="合同金额（万元）" placeholder="选填" :maxlength="64" />
      </el-form-item>
      <el-form-item label="优先级">
        <el-select v-model="fields.priority" aria-label="优先级" placeholder="选填" clearable :value-on-clear="''" class="field-control">
          <el-option v-for="(_, priority) in projectPriorityTypes" :key="priority" :value="priority" :label="priority" />
        </el-select>
      </el-form-item>
      <el-form-item v-for="field in contactFields" :key="field.key" :label="field.label">
        <TextField v-model="fields[field.key]" :label="field.label" :choices="projects.map(item => item[field.key])" :maxlength="field.max" />
      </el-form-item>
      <el-form-item label="项目备注" class="span-all"><el-input v-model="fields.note" type="textarea" :rows="3" :maxlength="10000" aria-label="项目备注" /></el-form-item>
    </el-form>
    <template #footer>
      <el-button @click="open = false">取消</el-button>
      <el-button type="primary" :loading="busy" :disabled="!fields.title.trim()" @click="save">保存项目</el-button>
    </template>
  </el-dialog>
</template>
