<script setup lang="ts">
import type { Stage } from './types';

withDefaults(defineProps<{ stage?: Stage | null; fallback?: string; size?: 'small' | 'default' }>(), {
  fallback: '未设置阶段',
  size: 'small',
});
</script>

<template>
  <el-tag class="stage-tag" effect="light" :size="size" :style="{'--stage-color':stage?.color || 'var(--subtle)'}">
    {{ stage?.name || fallback }}
  </el-tag>
</template>
