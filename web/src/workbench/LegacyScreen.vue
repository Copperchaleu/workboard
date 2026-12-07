<script setup lang="ts">
import { ref, watch } from 'vue';
import { api, changed, fail, projects } from './client';
import { labels, projectHref, recordTitle, type Kind, type Project, type RecordItem } from './types';
import ProjectEditor from './ProjectEditor.vue';
import RecordEditor from './RecordEditor.vue';
import RecordPane from './RecordPane.vue';

const props = defineProps<{id:number;kind:Kind}>();
const record = ref<RecordItem>();
const editing = ref(false);
const linking = ref(false);
const creating = ref(false);
const linkId = ref<number>();
const error = ref('');
const busy = ref(false);

watch(() => props.id,async id => {
  error.value='';
  busy.value=true;
  try {
    const row = await api<RecordItem>(`/records/${id}`);
    if (props.id !== id) return;
    record.value=row;
    if (row.managed_project) window.location.hash=projectHref(row.managed_project.id,row.kind,row.kind,row.id);
  } catch (reason) { error.value = reason instanceof Error ? reason.message : String(reason); }
  finally { busy.value=false; }
},{immediate:true});

async function associate(id:number) {
  if (busy.value || !record.value) return;
  busy.value=true;
  try {
    await api(`/projects/${id}/records/${props.id}`,{method:'PUT'});
    window.location.hash=projectHref(id,record.value.kind,record.value.kind,props.id);
    await changed();
  } catch (reason) { fail(reason); }
  finally { busy.value=false; }
}
function newProject(project:Project) { void associate(project.id); }
function back() { window.location.hash = props.kind; }
</script>

<template>
  <article class="page" v-loading="busy">
    <a class="back-link" :href="`#${kind}`">‹ 返回{{ labels[kind] }}</a>
    <el-alert v-if="error" :title="error" type="error" show-icon :closable="false" />
    <template v-if="record">
      <header class="page-heading"><div><h1>{{ recordTitle(record) }}</h1><p class="muted">历史台账 · {{ record.linked_to_deleted_project ? '所属项目已删除' : '待关联项目' }}</p></div></header>
      <section class="panel"><RecordPane :record-id="id" @edit="editing=true" @associate="linking=true" @remove="back" /></section>
      <RecordEditor v-if="kind !== 'litigation'" v-model="editing" :kind="kind" :record="record" @saved="record=$event" />
      <el-dialog v-model="linking" title="关联原有台账" width="min(94vw, 555px)">
        <el-select v-model="linkId" filterable class="field-control" placeholder="选择项目" aria-label="选择已有项目">
          <el-option v-for="project in projects" :key="project.id" :value="project.id" :label="[project.title,project.project_number].filter(Boolean).join(' · ')" />
        </el-select>
        <template #footer><el-button @click="creating=true">新建项目</el-button><el-button type="primary" :disabled="!linkId" :loading="busy" @click="linkId && associate(linkId)">关联项目</el-button></template>
      </el-dialog>
      <ProjectEditor v-model="creating" :initial-title="recordTitle(record)" @saved="newProject" />
    </template>
  </article>
</template>
