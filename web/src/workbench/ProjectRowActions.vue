<script setup lang="ts">
import { projectHref, type Project } from './types';

defineProps<{project:Project; busy:boolean}>();
const emit = defineEmits<{edit:[project:Project]; remove:[project:Project]}>();
</script>

<template>
  <div class="actions project-row-actions">
    <el-button tag="a" :href="projectHref(project.id)" link type="primary">详情</el-button>
    <el-button link type="primary" :disabled="busy" @click="emit('edit',project)">编辑</el-button>
    <el-button link type="danger" :loading="busy" @click="emit('remove',project)">删除</el-button>
  </div>
</template>

<style scoped>
.project-row-actions { justify-content: flex-end; flex-wrap: nowrap; }
</style>
