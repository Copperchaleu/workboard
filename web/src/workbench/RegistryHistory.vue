<script setup lang="ts">
import { computed, ref } from 'vue';
import { ElTimeline, ElTimelineItem } from 'element-plus';
import { api, fail, projects } from './client';
import { historyActions, historyFields, openVersionPath, relations, stamp, type Evidence, type RegistryChange,
  type RegistryEntity, type RelationType } from './registry';

const props=defineProps<{ changes:RegistryChange[]; entities:RegistryEntity[] }>();
const kind=ref('');
const query=ref('');
const kinds={company:'工商信息',person:'人员信息',relation:'关系变更',file:'公司文件'} as const;
const formerRelationLabels: Record<string,string>={supplier:'供应',partner:'合作',other:'其他业务关系'};
const names=computed(() => new Map(props.entities.map(entity=>[entity.id,entity.name])));
const displayed=computed(() => {
  const keyword=query.value.trim().toLocaleLowerCase();
  return props.changes.filter(row => (!kind.value || kind.value===row.kind) && (!keyword ||
    [row.source,row.note,...Object.keys(row.diff).map(key=>historyFields[key] ?? key),JSON.stringify(row.diff)]
      .some(value=>value.toLocaleLowerCase().includes(keyword))));
});
function value(key:string, content:unknown):string {
  if (content===null || content===undefined || content==='') return '—';
  if (typeof content==='boolean') return content ? '是' : '否';
  if (Array.isArray(content)) return content.join('、') || '—';
  if (typeof content==='object') return Object.entries(content).map(([label,text])=>label+' '+String(text)).join('\n') || '—';
  if (['from_id','to_id','company_id','upper_shareholder_id'].includes(key) && typeof content==='number') return names.value.get(content) ?? '主体 '+content;
  if (key==='project_id') return projects.value.find(project=>project.id===content)?.title ?? '项目 '+content;
  if (key==='type' && typeof content==='string') {
    return Object.hasOwn(relations,content) ? relations[content as RelationType].label : formerRelationLabels[content] ?? content;
  }
  return String(content);
}
async function openEvidence(file:Evidence) {
  try { await api(openVersionPath(file.company_id,file.file_id,file.version_id),{data:{}}); }
  catch (reason) { fail(reason); }
}
</script>

<template>
  <section class="stack" aria-label="变更历史">
    <div class="history-toolbar">
      <el-input v-model="query" clearable placeholder="搜索字段、前后值或变更说明" aria-label="搜索变更历史" />
      <el-select v-model="kind" clearable placeholder="全部变更" aria-label="筛选变更类型">
        <el-option v-for="(label,key) in kinds" :key="key" :label="label" :value="key" />
      </el-select>
    </div>
    <el-empty v-if="!displayed.length" description="暂无匹配的变更记录" :image-size="62" />
    <el-timeline v-else class="registry-history-timeline">
      <el-timeline-item v-for="row in displayed" :key="row.id" :timestamp="row.effective_date || '生效日期待补'" placement="top">
        <details class="history-entry">
          <summary><strong>{{ kinds[row.kind] }} · {{ historyActions[row.action] ?? row.action }}</strong>
            <span class="muted">录入 {{ stamp(row.recorded_at) }}</span></summary>
          <p v-if="row.source || row.note" class="muted">{{ [row.source,row.note].filter(Boolean).join(' · ') }}</p>
          <div class="history-details">
            <table>
              <thead><tr><th scope="col">字段</th><th scope="col">变更前</th><th scope="col">变更后</th></tr></thead>
              <tbody><tr v-for="(pair,key) in row.diff" :key="key">
                <th scope="row">{{ historyFields[key] ?? key }}</th><td>{{ value(key,pair.before) }}</td><td>{{ value(key,pair.after) }}</td>
              </tr></tbody>
            </table>
          </div>
          <div v-if="row.evidence.length" class="actions history-evidence"><span>留档依据</span><el-button v-for="file in row.evidence"
            :key="file.version_id" link type="primary" @click="openEvidence(file)">{{ file.filename }} · V{{ file.number }}</el-button></div>
        </details>
      </el-timeline-item>
    </el-timeline>
  </section>
</template>

<style scoped>
.history-toolbar { display:grid; grid-template-columns:minmax(0,1fr) minmax(108px,162px); gap:8px; }
.registry-history-timeline { padding-inline-start:4px; margin:4px 0 0; }
.history-entry summary { cursor:pointer; overflow-wrap:anywhere; }
.history-entry summary .muted { margin-left:9px; font-size:.82rem; }
.history-entry p { margin:5px 0; white-space:pre-wrap; overflow-wrap:anywhere; }
.history-details { margin-top:8px; }
.history-details table { width:100%; table-layout:fixed; border-collapse:collapse; font-size:.88rem; }
.history-details th, .history-details td { text-align:left; padding:6px; border-bottom:1px solid var(--stroke); overflow-wrap:anywhere; white-space:pre-wrap; }
.history-details th:first-child { width:24%; }
.history-details thead { color:var(--subtle); background:var(--table-head); }
.history-evidence { margin-top:7px; }
.history-evidence .el-button { max-width:100%; margin-left:0; white-space:normal; }
</style>
