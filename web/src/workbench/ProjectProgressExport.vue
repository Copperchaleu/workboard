<script setup lang="ts">
import { computed, ref } from 'vue';
import { apiBlob, fail } from './client';

const open = defineModel<boolean>({required:true});
const props = defineProps<{projectIds:number[]}>();
const startDate = ref<string | null>(null);
const endDate = ref<string | null>(null);
const exporting = ref(false);
const reversed = computed(() => Boolean(startDate.value && endDate.value && startDate.value > endDate.value));
const exportData = computed(() => props.projectIds.length && startDate.value && endDate.value && !reversed.value
  ? {project_ids:props.projectIds, start_date:startDate.value, end_date:endDate.value}
  : null);

async function exportProgress() {
  const data = exportData.value;
  if (!data || exporting.value) return;
  exporting.value = true;
  try {
    const workbook = await apiBlob('/projects/progress-export', {data});
    const url = URL.createObjectURL(workbook);
    const download = document.createElement('a');
    download.href = url;
    download.download = `项目进展-${data.start_date}-${data.end_date}.xlsx`;
    document.body.append(download);
    download.click();
    download.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    open.value = false;
  } catch (reason) { fail(reason); }
  finally { exporting.value = false; }
}
</script>

<template>
  <el-dialog v-model="open" title="导出项目进展" width="min(94vw, 510px)" :close-on-click-modal="false"
    :close-on-press-escape="!exporting" :show-close="!exporting">
    <p class="muted export-description">已选 {{ projectIds.length }} 个项目。按进展发生日期导出，包含起止日。</p>
    <el-form label-position="top" class="form-grid" :disabled="exporting" @submit.prevent="exportProgress">
      <el-form-item label="开始日期" required>
        <el-date-picker v-model="startDate" type="date" format="YYYY-MM-DD" value-format="YYYY-MM-DD"
          aria-label="开始日期" placeholder="选择开始日期" class="field-control" popper-class="project-export-calendar" />
      </el-form-item>
      <el-form-item label="结束日期" required :error="reversed ? '结束日期不能早于开始日期。' : undefined">
        <el-date-picker v-model="endDate" type="date" format="YYYY-MM-DD" value-format="YYYY-MM-DD"
          aria-label="结束日期" placeholder="选择结束日期" class="field-control" popper-class="project-export-calendar" />
      </el-form-item>
    </el-form>
    <template #footer>
      <el-button :disabled="exporting" @click="open=false">取消</el-button>
      <el-button type="primary" :disabled="!exportData" :loading="exporting" @click="exportProgress">下载 Excel</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.export-description { margin-bottom: 12px; }
:global(.project-export-calendar .el-date-picker) { width: min(322px, calc(100vw - 16px)); }
:global(.project-export-calendar .el-date-picker .el-picker-panel__content) { width: auto; }
</style>
