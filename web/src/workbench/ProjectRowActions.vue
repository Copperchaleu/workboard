<script setup lang="ts">
import { Delete, EditPen } from '@element-plus/icons-vue';
import { projectHref, type Project } from './types';

defineProps<{project:Project; busy:boolean}>();
const emit = defineEmits<{edit:[project:Project]; remove:[project:Project]}>();
</script>

<template>
  <div class="actions project-row-actions">
    <el-button tag="a" :href="projectHref(project.id)" link type="primary">详情</el-button>
    <el-button text circle type="primary" size="small" :icon="EditPen" aria-label="编辑" title="编辑项目" :disabled="busy" @click="emit('edit',project)" />
    <el-button text circle type="danger" size="small" :icon="Delete" aria-label="删除" title="删除项目" :loading="busy" @click="emit('remove',project)" />
  </div>
</template>

<style scoped>
.project-row-actions { justify-content: flex-end; flex-wrap: nowrap; gap: 4px; white-space: nowrap; }
.project-row-actions :deep(.el-icon) { font-size: 14px; }
</style>
