<script setup lang="ts">
import { ElColorPicker } from 'element-plus';
import { ref, watch } from 'vue';
import TextField from './TextField.vue';
import { api, changed, fail, newKey } from './client';
import type { ProjectDetail, Stage } from './types';

type StageDraft = Omit<Stage, 'color'> & {color: string | null};
const stageColors = ['#2563EB','#0891B2','#D97706','#7C3AED','#15803D','#BE185D','#B91C1C','#475569'];
const open = defineModel<boolean>({required: true});
const props = defineProps<{project?: ProjectDetail}>();
const emit = defineEmits<{ saved: [] }>();
const items = ref<StageDraft[]>([]);
const current = ref<string | null>(null);
const busy = ref(false);
const error = ref('');

watch(open, async (visible) => {
  if (!visible) return;
  error.value = '';
  current.value = props.project?.current_stage_id ?? null;
  busy.value = true;
  try {
    const stages = props.project?.stages ?? await api<Stage[]>('/projects/stage-template');
    items.value = stages.map(stage => ({...stage, color:stage.color ?? '#64748B'}));
  } catch (reason) { fail(reason); open.value = false; }
  finally { busy.value = false; }
}, {immediate: true});

function move(index: number, delta: number) {
  const item = items.value[index];
  items.value.splice(index, 1);
  items.value.splice(index + delta, 0, item);
}
function remove(index: number) {
  const [stage] = items.value.splice(index, 1);
  if (current.value === stage.id) current.value = null;
}
async function save() {
  if (busy.value) return;
  if (!items.value.length || items.value.some(stage => !stage.name.trim())) {
    error.value = '请填写阶段名称，至少保留一个阶段。'; return;
  }
  if (items.value.some(stage => !/^#[0-9a-f]{6}$/i.test(stage.color ?? ''))) {
    error.value = '请为每个阶段选择颜色。'; return;
  }
  if (props.project && !current.value) { error.value = '请选择当前阶段。'; return; }
  busy.value = true;
  try {
    const body = {stages: items.value.map(stage => ({...stage, name: stage.name.trim()}))};
    if (props.project) {
      await api(`/projects/${props.project.id}/stages`, {method:'PUT', data:{...body, current_stage_id: current.value}});
      await changed();
    } else await api('/projects/stage-template', {method:'PUT', data:body});
    open.value = false;
    emit('saved');
  } catch (reason) { fail(reason); }
  finally { busy.value = false; }
}
</script>

<template>
  <el-drawer v-model="open" :title="project ? '调整项目阶段' : '默认生命周期模板'" size="min(100%, 590px)" :close-on-click-modal="false">
    <div v-loading="busy" class="stack">
      <p v-if="!project" class="muted">新建项目时采用此模板。</p>
      <el-alert v-if="error" :title="error" type="warning" :closable="false" show-icon />
      <el-form v-if="project" label-position="top">
        <el-form-item label="当前阶段">
          <el-select v-model="current" placeholder="选择当前阶段" aria-label="当前阶段" class="field-control">
            <el-option v-for="stage in items" :key="stage.id" :value="stage.id" :label="stage.name || '未命名阶段'" />
          </el-select>
        </el-form-item>
      </el-form>
      <div v-for="(stage,index) in items" :key="stage.id" class="stage-row">
        <span class="muted stage-index">{{ index + 1 }}</span>
        <div class="stage-fields">
          <TextField v-model="stage.name" label="阶段名称" placeholder="阶段名称" :maxlength="80" />
          <div class="stage-color">
            <span class="muted">颜色</span>
            <ElColorPicker v-model="stage.color" aria-label="阶段颜色" color-format="hex"
              :predefine="stageColors" :clearable="false" :persistent="false" />
          </div>
        </div>
        <div class="actions">
          <el-button :disabled="index === 0" link aria-label="上移阶段" @click="move(index,-1)">上移</el-button>
          <el-button :disabled="index === items.length - 1" link aria-label="下移阶段" @click="move(index,1)">下移</el-button>
          <el-button link type="danger" aria-label="删除阶段" @click="remove(index)">删除</el-button>
        </div>
      </div>
      <div><el-button @click="items.push({id:newKey(),name:'',color:null})">新增阶段</el-button></div>
    </div>
    <template #footer>
      <el-button @click="open = false">取消</el-button>
      <el-button type="primary" :loading="busy" @click="save">保存阶段</el-button>
    </template>
  </el-drawer>
</template>

<style scoped>
.stage-fields {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.stage-color { display: flex; align-items: center; gap: 5px; white-space: nowrap; }
</style>
