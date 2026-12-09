<script setup lang="ts">
import { computed, ref } from 'vue';
import { Plus } from '@element-plus/icons-vue';
import { api, changed, confirmAction, fail } from './client';
import StageTag from './StageTag.vue';
import { collectionRecordLabels, progressPath, type Activity, type MatterKind, type Project } from './types';

const props = defineProps<{ project: Project; kind: MatterKind; entries: Activity[] }>();
const emit = defineEmits<{ record: [activity?: Activity] }>();
const deleting = ref<string>();
const title = computed(() => props.kind === 'collection' ? collectionRecordLabels.title : '案件进展');
const caseNumbers = computed(() => new Map(props.project.records.map(record => [record.id, record.case_number])));

async function remove(item: Activity) {
  if (deleting.value) return;
  const path = progressPath(props.project.id, item);
  deleting.value = item.id;
  try {
    if (!await confirmAction(`删除这条${title.value}？`)) return;
    await api(path, {method:'DELETE'});
    await changed();
  } catch (reason) { fail(reason); }
  finally { deleting.value = undefined; }
}
</script>

<template>
  <section class="panel stack" :aria-label="title">
    <div class="panel-title">
      <h2>{{ title }}</h2>
      <el-button type="primary" :icon="Plus" @click="emit('record')">{{ kind === 'collection' ? collectionRecordLabels.createAction : '记进展' }}</el-button>
    </div>
    <ol v-if="entries.length" class="activity-list">
      <li v-for="item in entries" :key="item.id">
        <time :datetime="item.date || undefined">{{ item.date || '日期待补' }}</time>
        <div>
          <div v-if="item.stage || item.category" class="actions">
            <StageTag v-if="item.stage" :stage="item.stage" />
            <el-tag v-if="item.category" size="small" effect="plain" type="info">{{ item.category }}</el-tag>
          </div>
          <p v-if="kind === 'litigation' && item.record_id" class="muted wrap-text">{{ [item.title, caseNumbers.get(item.record_id)].filter(Boolean).join(' · ') }}</p>
          <p v-if="item.note" class="wrap-text">{{ item.note }}</p>
          <p v-if="item.promise_date" class="muted">承诺付款 {{ item.promise_date }}</p>
          <p v-if="item.appointment_date" class="muted">庭期 {{ item.appointment_date }}</p>
        </div>
        <div class="actions">
          <el-button link type="primary" @click="emit('record', item)">编辑</el-button>
          <el-button link type="danger" :disabled="Boolean(deleting)" @click="remove(item)">删除</el-button>
        </div>
      </li>
    </ol>
    <p v-else class="muted">{{ kind === 'collection' ? collectionRecordLabels.empty + '。' : '尚未记录案件进展。' }}</p>
  </section>
</template>
