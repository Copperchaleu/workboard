<script setup lang="ts">
import { computed } from 'vue';
import { projects } from './client';
import { relationLabel, relations, type RegistryEntity, type RegistryRelation } from './registry';
import { projectHref } from './types';
const props=defineProps<{ relation:RegistryRelation; entities:Map<number,RegistryEntity>; readonly?:boolean }>();
const emit=defineEmits<{edit:[]; archive:[]; select:[id:number]}>();
const source=computed(()=>props.entities.get(props.relation.from_id));
const target=computed(()=>props.entities.get(props.relation.to_id));
const project=computed(()=>projects.value.find(item=>item.id===props.relation.project_id));
</script>

<template>
  <div class="stack relation-summary">
    <header class="panel-title"><h2>{{ relationLabel(relation) }}</h2><el-tag v-if="relation.archived" size="small" type="info">已停用</el-tag></header>
    <dl>
      <dt>{{ relations[relation.type].from }}</dt><dd v-if="source"><el-button link type="primary" @click="emit('select',source.id)">{{ source.name }}</el-button></dd><dd v-else>—</dd>
      <dt>{{ relations[relation.type].to }}</dt><dd v-if="target"><el-button link type="primary" @click="emit('select',target.id)">{{ target.name }}</el-button></dd><dd v-else>—</dd>
      <template v-if="relation.subscribed"><dt>认缴出资</dt><dd>{{ relation.subscribed }}</dd></template>
      <template v-if="relation.paid"><dt>实缴出资</dt><dd>{{ relation.paid }}</dd></template>
      <template v-if="relation.starts_on || relation.ends_on"><dt>关系期间</dt><dd>{{ relation.starts_on || '—' }} 至 {{ relation.ends_on || '—' }}</dd></template>
      <template v-if="project"><dt>关联项目</dt><dd><a :href="projectHref(project.id,'overview')">{{ project.title }}</a></dd></template>
    </dl>
    <p v-if="relation.note" class="muted">{{ relation.note }}</p>
    <div v-if="!readonly" class="actions"><el-button size="small" @click="emit('edit')">编辑关系</el-button>
      <el-button size="small" :type="relation.archived ? 'primary' : 'danger'" plain @click="emit('archive')">{{ relation.archived ? '恢复' : '停用' }}</el-button></div>
  </div>
</template>

<style scoped>
.relation-summary h2, .relation-summary dl, .relation-summary p { margin:0; }
.relation-summary dl { display:grid; grid-template-columns:76px minmax(0,1fr); gap:8px; font-size:.86rem; }
.relation-summary dt { color:var(--subtle); font-weight:600; }
.relation-summary dd { margin:0; overflow-wrap:anywhere; }
.relation-summary dd .el-button { max-width:100%; white-space:normal; text-align:left; }
.relation-summary p { white-space:pre-wrap; overflow-wrap:anywhere; }
</style>
