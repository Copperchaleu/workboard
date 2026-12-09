<script setup lang="ts">
import TextField from './TextField.vue';
import type { ChangeDetails } from './registry';

const change = defineModel<ChangeDetails>({required:true});
defineProps<{ evidence?:{id:number;label:string}[] }>();
</script>

<template>
  <fieldset class="registry-change-fields span-all">
    <legend>变更留痕</legend>
    <div class="form-grid">
      <el-form-item label="生效日期"><el-date-picker v-model="change.effective_date" value-format="YYYY-MM-DD"
        aria-label="生效日期" placeholder="日期待补可留空" class="field-control" /></el-form-item>
      <el-form-item label="资料来源"><TextField v-model="change.source" label="资料来源" :maxlength="200" :trigger-on-focus="false"
        :choices="['营业执照','公司章程','股东会决议','企业登记资料','天眼查']" /></el-form-item>
      <el-form-item v-if="evidence?.length" label="留档依据" class="span-all"><el-select v-model="change.file_version_ids" multiple filterable
        collapse-tags collapse-tags-tooltip aria-label="留档依据" placeholder="选择档案版本" class="field-control">
        <el-option v-for="file in evidence" :key="file.id" :label="file.label" :value="file.id" />
      </el-select></el-form-item>
      <el-form-item label="变更说明" class="span-all"><el-input v-model="change.note" aria-label="变更说明" type="textarea" :rows="2" :maxlength="4000" /></el-form-item>
    </div>
  </fieldset>
</template>

<style scoped>
.registry-change-fields { border:1px solid var(--stroke); border-radius:9px; min-width:0; margin:4px 0 0; padding:8px 12px 0; }
.registry-change-fields legend { padding-inline:6px; font-weight:650; }
</style>
