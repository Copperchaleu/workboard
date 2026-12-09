<script setup lang="ts">
import { computed } from 'vue';
import { Document, Grid, Tickets } from '@element-plus/icons-vue';
import type { FileItem } from './types';

const props = defineProps<{ file: FileItem; unavailable?: boolean }>();
const extension = computed(() => props.file.name.match(/\.([a-z0-9]{1,10})$/i)?.[1].toUpperCase());
const format = computed(() => {
  const value = extension.value;
  if (value === 'PDF') return {icon:Tickets, color:'var(--warning)'};
  if (value === 'XLSX' || value === 'XLS' || value === 'CSV') return {icon:Grid, color:'#22734f'};
  return {icon:Document, color:'var(--brand)'};
});
const units = ['B','KB','MB','GB'];
const number = new Intl.NumberFormat('zh-CN', {maximumFractionDigits:1});
const size = computed(() => {
  const bytes = props.file.size;
  if (bytes === undefined || !Number.isFinite(bytes) || bytes < 0) return '';
  const level = bytes < 1024 ? 0 : Math.min(units.length - 1, Math.floor(Math.log(bytes) / Math.log(1024)));
  return number.format(bytes / 1024 ** level) + ' ' + units[level];
});
</script>

<template>
  <div class="file-summary">
    <el-icon class="file-format" :style="{'--file-tone':format.color}" aria-hidden="true"><component :is="format.icon" /></el-icon>
    <div class="file-summary-name">
      <strong>{{ file.relative_path }}</strong>
      <p v-if="extension || size || unavailable" class="muted">{{ [extension,size,unavailable ? '文件暂不可访问' : ''].filter(Boolean).join(' · ') }}</p>
    </div>
  </div>
</template>

<style scoped>
.file-summary { display:flex; align-items:center; gap:9px; min-width:0; }
.file-format {
  width:34px; height:34px; flex:none; border-radius:8px; font-size:17px;
  color:var(--file-tone); background:var(--soft-surface);
  background:color-mix(in srgb,var(--file-tone) 12%,var(--surface));
}
.file-summary-name { min-width:0; overflow-wrap:anywhere; }
.file-summary-name strong { font-size:13px; font-weight:660; }
.file-summary-name .muted { font-size:12px; }
</style>
