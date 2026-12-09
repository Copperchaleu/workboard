<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import TextField from './TextField.vue';
import { api, changed, fail, newKey, projects, revision, today } from './client';
import { progressPath, projectOptionLabel, type Activity, type MatterKind, type Project, type ProjectDetail, type Stage } from './types';

type Context = 'general' | MatterKind;
type TodoDraft = {title:string; note:string; due_date:string; projectId?:number};
const props = defineProps<{project?:Project; context?:Context; activity?:Activity; shortcut?:boolean; initialTodo?:TodoDraft}>();
const emit = defineEmits<{saved:[activityId:string]; saving:[value:boolean]}>();
const projectId = ref<number>();
const stageId = ref<string>();
const fetchedStages = ref<Stage[]>([]);
const stageLoading = ref(false);
const stageError = ref(false);
const stageRetry = ref(0);
const day = ref(today());
const note = ref('');
const promise = ref('');
const category = ref('');
const appointment = ref('');
const next = ref(false);
const todoTitle = ref('');
const todoDue = ref('');
const saving = ref(false);
const creatingTodo = computed(() => Boolean(props.initialTodo));
const includeTodo = computed(() => creatingTodo.value || next.value);
const project = computed(() => props.project ?? projects.value.find(item => item.id === projectId.value));
const inlineStages = computed(() => (project.value as ProjectDetail | undefined)?.stages);
const stages = computed(() => inlineStages.value ?? fetchedStages.value);
const selectedStage = computed(() => stages.value.find(stage => stage.id === stageId.value));
const previousStage = computed(() => props.activity?.stage);
const removedStage = computed(() => previousStage.value && !stages.value.some(stage => stage.id === previousStage.value?.id) ? previousStage.value : undefined);
const matterKind = computed(() => {
  if (props.activity) return asMatterKind(props.activity.record_kind);
  if (!selectedStage.value) return undefined;
  if (props.context && props.context !== 'general') return props.context;
  return asMatterKind(selectedStage.value.id);
});
const quickNote = computed(() => props.activity?.type === 'quick_note');
const categoryOptions = computed(() => matterKind.value === 'litigation'
  ? ['立案','举证','开庭','仲裁','和解','履行','执行','机构沟通','对方沟通'] : ['电话沟通','邮件沟通','会议沟通','催款函','律师函','送达回执']);
const validStage = computed(() => Boolean(selectedStage.value || (props.activity && stageId.value === previousStage.value?.id)));
const ready = computed(() => Boolean(project.value && !stageLoading.value && !stageError.value && validStage.value && day.value && note.value.trim() &&
  (!creatingTodo.value || todoTitle.value.trim())));
let requestId = newKey();
let categoryLookup: {kind: MatterKind; atRevision: number; choices: Promise<string[]>} | undefined;

function asMatterKind(value: string | null | undefined): MatterKind | undefined {
  return value === 'collection' || value === 'litigation' ? value : undefined;
}
function loadCategoryChoices(): Promise<string[]> {
  const kind = matterKind.value;
  if (!kind) return Promise.resolve([]);
  const atRevision = revision.value;
  if (categoryLookup?.kind === kind && categoryLookup.atRevision === atRevision) return categoryLookup.choices;
  const choices = api<string[]>(`/projects/progress-categories?kind=${kind}`).catch(() => {
    if (categoryLookup?.choices === choices) categoryLookup = undefined;
    return [];
  });
  categoryLookup = {kind, atRevision, choices};
  return choices;
}
function reset() {
  const activity = props.activity;
  const draft = props.initialTodo;
  projectId.value = props.project?.id ?? draft?.projectId;
  stageId.value = activity?.stage?.id;
  day.value = activity?.date || today();
  note.value = activity?.note ?? draft?.note ?? '';
  promise.value = activity?.promise_date ?? '';
  category.value = activity?.category ?? '';
  appointment.value = activity?.appointment_date ?? '';
  next.value = false;
  todoTitle.value = draft?.title ?? '';
  todoDue.value = draft?.due_date ?? '';
  requestId = newKey();
}
function todoDraft(): TodoDraft {
  return {title:todoTitle.value, note:note.value, due_date:todoDue.value, projectId:project.value?.id};
}
defineExpose({todoDraft});
watch(() => [props.project?.id, props.context, props.activity?.id], reset, {immediate:true});
watch(() => project.value?.id, () => { stageId.value = previousStage.value?.id; });
watch([() => project.value?.id, inlineStages, revision, stageRetry], async ([id, embedded], [previousId], onCleanup) => {
  if (id !== previousId) fetchedStages.value = [];
  stageError.value = false;
  stageLoading.value = Boolean(id && !embedded);
  if (!id || embedded) return;
  const controller = new AbortController();
  onCleanup(() => controller.abort());
  try {
    const detail = await api<ProjectDetail>(`/projects/${id}`, {signal:controller.signal});
    if (!controller.signal.aborted) fetchedStages.value = detail.stages;
  } catch {
    if (!controller.signal.aborted) stageError.value = true;
  } finally {
    if (!controller.signal.aborted) stageLoading.value = false;
  }
}, {immediate:true});
watch(matterKind, (_kind, previous) => {
  if (props.activity || !previous) return;
  category.value = '';
  promise.value = '';
  appointment.value = '';
});
async function submit() {
  if (!ready.value || saving.value || !project.value) return;
  saving.value = true;
  emit('saving', true);
  try {
    const activity = props.activity;
    const kind = matterKind.value;
    const date = day.value;
    const content = note.value.trim();
    const stage = selectedStage.value && selectedStage.value.id !== previousStage.value?.id ? {stage_id:selectedStage.value.id} : {};
    const values = {event_date:date, note:content, ...stage};
    const details = {
      ...values,
      ...(kind ? {category:category.value.trim()} : {}),
      ...(kind === 'collection' ? {promise_date:promise.value || null} : {}),
      ...(kind === 'litigation' ? {appointment_date:appointment.value || null} : {}),
    };
    const todoTitleFallback = kind === 'collection' ? '跟进客户付款' : '跟进项目进展';
    let savedId: string;
    if (activity) {
      await api(progressPath(project.value.id, activity), {method:'PUT', data:quickNote.value ? values : details});
      savedId = activity.id;
    } else {
      const result = await api<Activity>(`/projects/${project.value.id}/notes`, {data:{...details, request_id:requestId,
        ...(kind ? {record_kind:kind} : {}),
        add_to_todos:includeTodo.value, todo_title:todoTitle.value.trim() || todoTitleFallback, todo_due_date:todoDue.value || null}});
      savedId = result.id;
    }
    const selected = projectId.value;
    categoryLookup = undefined;
    reset();
    if (props.shortcut) projectId.value = selected;
    emit('saved',savedId);
    await changed();
  } catch (reason) { fail(reason); }
  finally { saving.value = false; emit('saving', false); }
}
</script>

<template>
  <el-form label-position="top" class="form-grid progress-form" :disabled="saving" @submit.prevent="submit">
    <el-form-item v-if="!project || !props.project" label="所属项目" required class="span-all">
      <el-select v-model="projectId" filterable placeholder="搜索项目名称" aria-label="所属项目" class="field-control">
        <el-option v-for="item in projects" :key="item.id" :value="item.id" :label="projectOptionLabel(item)" />
      </el-select>
    </el-form-item>
    <p v-else class="selected-project span-all">{{ project.title }}</p>
    <el-form-item label="所属阶段" :required="!activity">
      <el-select v-model="stageId" filterable :disabled="!project || stageError || saving" :loading="stageLoading"
        :placeholder="!project ? '请先选择所属项目' : '请选择所属阶段'" aria-label="所属阶段" class="field-control">
        <el-option v-for="stage in stages" :key="stage.id" :value="stage.id" :label="stage.name">
          <span v-if="stage.color" class="stage-swatch" :style="{backgroundColor:stage.color}" aria-hidden="true" />{{ stage.name }}
        </el-option>
        <el-option v-if="removedStage" :value="removedStage.id" :label="`${removedStage.name}（已移除）`" disabled />
      </el-select>
      <div v-if="stageError" class="actions">
        <span class="muted">读取项目阶段失败。</span><el-button link type="primary" @click="stageRetry++">重试</el-button>
      </div>
    </el-form-item>
    <el-form-item label="发生日期" required>
      <el-date-picker v-model="day" type="date" value-format="YYYY-MM-DD" aria-label="发生日期" class="field-control" />
    </el-form-item>
    <el-form-item label="进展内容" required class="span-all">
      <el-input v-model="note" type="textarea" :rows="shortcut ? 3 : 5" :maxlength="10000"
        :placeholder="creatingTodo ? '进展内容也会作为待办备注' : '写下沟通结果或项目进展'" aria-label="进展内容" />
    </el-form-item>
    <el-form-item v-if="matterKind && !quickNote" label="业务节点">
      <TextField :key="matterKind" v-model="category" label="业务节点" :choices="categoryOptions" :load-choices="loadCategoryChoices"
        :maxlength="100" :disabled="saving" />
    </el-form-item>
    <el-form-item v-if="matterKind === 'litigation' && !quickNote" label="下次开庭或仲裁日期">
      <el-date-picker v-model="appointment" value-format="YYYY-MM-DD" aria-label="下次开庭或仲裁日期" class="field-control" />
    </el-form-item>
    <el-form-item v-if="matterKind === 'collection' && !quickNote" label="客户承诺日期">
      <el-date-picker v-model="promise" value-format="YYYY-MM-DD" aria-label="客户承诺日期" class="field-control" />
    </el-form-item>
    <el-form-item v-if="!activity && !creatingTodo" class="span-all spaced-form-item"><el-checkbox v-model="next">加入我的待办</el-checkbox></el-form-item>
    <template v-if="includeTodo && !activity">
      <el-form-item label="待办标题" :required="creatingTodo">
        <TextField v-model="todoTitle" label="待办标题" placeholder="如：跟进付款" :maxlength="200" :disabled="saving" />
      </el-form-item>
      <el-form-item label="截止日期"><el-date-picker v-model="todoDue" value-format="YYYY-MM-DD" aria-label="截止日期" class="field-control" /></el-form-item>
    </template>
    <div class="span-all"><el-button type="primary" :disabled="!ready" :loading="saving" native-type="submit">{{ creatingTodo ? '保存进展和待办' : '保存进展' }}</el-button></div>
  </el-form>
</template>

<style scoped>
.stage-swatch { display: inline-block; width: 9px; height: 9px; margin-right: 7px; border-radius: 50%; }
</style>
