<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue';
import ProgressForm from './ProgressForm.vue';
import { api, changed, confirmAction, fail, openFile } from './client';
import { editableProgress, kinds, labels, progressPath, projectHref, type Activity, type Kind, type Page, type ProjectDetail } from './types';

const props = defineProps<{ project: ProjectDetail; from: Page; openProgress?: boolean }>();
const typeLabels: Record<Activity['type'], string> = {
  hearing: '庭期', milestone: '台账登记', event: '进展', quick_note: '随心记', project_note: '项目进展',
  stage_change: '阶段调整', contract_version: '审核版本', appointment: '庭期', project_appointment: '庭期', receipt: '到账登记',
};
const filter = ref<Kind | 'all' | 'project'>('all');
const selectedId = ref<string>();
const form = ref<{ activity?: Activity }>();
const detailOpen = ref(false);
const deleting = ref(false);
const listPanel = ref<HTMLElement>();
const detailPanel = ref<HTMLElement>();
const detailHeading = ref<HTMLElement>();
const visible = computed(() => props.project.timeline.filter(matchesFilter).sort(compareCards));
const selected = computed(() => visible.value.find(item => item.id === selectedId.value) ?? visible.value[0]);
const historicalCase = computed(() => selected.value?.record_kind === 'litigation'
  ? props.project.records.find(row => row.id === selected.value?.record_id) : undefined);
const recordLink = computed(() => {
  const item = selected.value;
  if (!item?.record_id || !item.record_kind) return '';
  return projectHref(props.project.id, item.record_kind, props.from, item.record_kind === 'litigation' ? undefined : item.record_id);
});

function matchesFilter(item: Activity) {
  return filter.value === 'all' || (filter.value === 'project' ? !item.record_kind : item.record_kind === filter.value);
}
function compareCards(left: Activity, right: Activity) {
  const added = (right.added_order ?? 0) - (left.added_order ?? 0);
  if (added) return added;
  if (!left.added_order && left.date !== right.date) return right.date.localeCompare(left.date);
  return Number(editableProgress(right)) - Number(editableProgress(left));
}
function activityType(item: Activity) {
  return item.category || (item.type === 'milestone' && item.record_kind ? labels[item.record_kind] : typeLabels[item.type]);
}
function activityStage(item: Activity) { return item.stage ?? item.to_stage; }
function stageName(item: Activity) { return activityStage(item)?.name || '阶段未记录'; }
function stageStyle(item: Activity) {
  const color = activityStage(item)?.color;
  return { '--timeline-color': color && /^#[a-f\d]{6}$/i.test(color) ? color : '#64748b' };
}
function summary(item: Activity) {
  if (item.note) return item.note;
  if (item.payment) return `到账 ${item.payment} 万元`;
  if (item.promise_date) return `承诺付款 ${item.promise_date}`;
  return '';
}

async function showDetail() {
  detailOpen.value = true;
  await nextTick();
  if (!listPanel.value?.getClientRects().length) {
    detailHeading.value?.focus({ preventScroll: true });
    detailPanel.value?.scrollIntoView({ block: 'start' });
  }
}
function selectCard(item: Activity) {
  selectedId.value = item.id;
  void showDetail();
}
function openForm(activity?: Activity) {
  form.value = { activity };
  void showDetail();
}
async function returnToTimeline() {
  detailOpen.value = false;
  await nextTick();
  const currentCard = listPanel.value?.querySelector<HTMLButtonElement>('.timeline-card[aria-current="true"]');
  const target = currentCard ?? listPanel.value;
  target?.focus({ preventScroll: true });
  target?.scrollIntoView({ block: 'nearest' });
}
function revealSelection() {
  const item = props.project.timeline.find(row => row.id === selectedId.value);
  if (item && !matchesFilter(item)) filter.value = 'all';
}
function onSaved(id?: string) {
  form.value = undefined;
  if (id) selectedId.value = id;
  revealSelection();
}
watch(() => props.project.timeline, revealSelection);
watch(() => props.openProgress, open => { if (open) openForm(); }, { immediate: true });

async function removeActivity(item: Activity) {
  if (deleting.value) return;
  const projectId = props.project.id;
  const progress = editableProgress(item);
  const path = progress ? progressPath(projectId, item) : `/projects/${projectId}/timeline/${item.type}/${item.id.split(':').at(-1)}`;
  deleting.value = true;
  try {
    if (!await confirmAction(progress ? '删除这条进展？' : '从时间线删除这张卡片？相关业务记录会保留。')) return;
    await api(path, { method: 'DELETE' });
    await changed();
  } catch (reason) { fail(reason); }
  finally { deleting.value = false; }
}
</script>

<template>
  <div class="timeline-workbench">
    <div class="timeline-layout" :class="{ 'timeline-detail-open': detailOpen }">
      <section ref="listPanel" class="panel stack timeline-list-panel" aria-label="项目时间线" tabindex="-1">
        <div class="panel-title timeline-toolbar">
          <h2>项目时间线</h2>
          <div class="actions">
            <el-select v-model="filter" :disabled="Boolean(form)" size="small" aria-label="筛选项目时间线" class="timeline-filter" @change="selectedId = undefined">
              <el-option value="all" label="全部记录" />
              <el-option value="project" label="项目进展" />
              <el-option v-for="kind in kinds" :key="kind" :value="kind" :label="labels[kind]" />
            </el-select>
            <el-button size="small" type="primary" :disabled="Boolean(form)" @click="openForm()">记录进展</el-button>
          </div>
        </div>
        <ol v-if="visible.length" class="timeline-items">
          <li v-for="item in visible" :key="item.id" class="timeline-entry" :style="stageStyle(item)">
            <time class="timeline-date" :datetime="item.date || undefined">{{ item.date || '日期待补' }}</time>
            <span class="timeline-marker" aria-hidden="true" />
            <button type="button" class="timeline-card" :aria-current="item.id === selected?.id ? 'true' : undefined"
              :disabled="Boolean(form)" @click="selectCard(item)">
              <span class="timeline-card-labels">
                <span class="timeline-stage">{{ stageName(item) }}</span>
                <span v-if="activityType(item) !== stageName(item)" class="timeline-kind">{{ activityType(item) }}</span>
              </span>
              <strong class="timeline-card-title">{{ item.title }}</strong>
              <span v-if="summary(item)" class="timeline-card-summary clamp">{{ summary(item) }}</span>
            </button>
          </li>
        </ol>
        <el-empty v-else description="暂无进展记录" :image-size="66" />
      </section>

      <section ref="detailPanel" class="panel stack timeline-detail-panel" aria-label="时间线详情">
        <div class="panel-title">
          <h2 ref="detailHeading" tabindex="-1">{{ form ? (form.activity ? '编辑进展' : '新增进展') : '记录详情' }}</h2>
          <el-button v-if="form" size="small" @click="form = undefined">取消</el-button>
          <div v-else class="actions">
            <el-button size="small" class="timeline-back" @click="returnToTimeline">返回时间线</el-button>
            <el-button v-if="selected" type="danger" plain size="small" :loading="deleting" @click="removeActivity(selected)">删除</el-button>
          </div>
        </div>
        <ProgressForm v-if="form" :project="project" :activity="form.activity" @saved="onSaved" />
        <template v-else-if="selected">
          <div class="timeline-detail-header" :style="stageStyle(selected)">
            <div class="timeline-card-labels">
              <span class="timeline-stage">{{ stageName(selected) }}</span>
              <span v-if="activityType(selected) !== stageName(selected)" class="timeline-kind">{{ activityType(selected) }}</span>
            </div>
            <h3>{{ selected.title }}</h3>
          </div>
          <dl class="record-facts timeline-facts">
            <div><dt>日期</dt><dd><time :datetime="selected.date || undefined">{{ selected.date || '日期待补' }}</time></dd></div>
            <div v-if="selected.record_number"><dt>合同编号</dt><dd>{{ selected.record_number }}</dd></div>
            <div v-if="historicalCase?.case_number"><dt>案号</dt><dd>{{ historicalCase.case_number }}</dd></div>
            <div v-if="historicalCase?.court_name"><dt>原登记机构</dt><dd>{{ historicalCase.court_name }}</dd></div>
            <div v-if="historicalCase?.court_contact_name"><dt>原登记机构联系人</dt><dd>{{ historicalCase.court_contact_name }}</dd></div>
            <div v-if="historicalCase?.court_contact"><dt>原登记机构联系方式</dt><dd>{{ historicalCase.court_contact }}</dd></div>
            <div v-if="selected.payment"><dt>到账金额</dt><dd>{{ selected.payment }} 万元</dd></div>
            <div v-if="selected.promise_date"><dt>承诺付款日期</dt><dd>{{ selected.promise_date }}</dd></div>
            <div v-if="selected.appointment_date && selected.type !== 'appointment' && selected.type !== 'project_appointment'"><dt>庭期</dt><dd>{{ selected.appointment_date }}</dd></div>
          </dl>
          <p v-if="selected.note" class="wrap-text">{{ selected.note }}</p>
          <div v-if="selected.record_kind !== 'litigation' && selected.record_id && selected.attachments?.length" class="timeline-attachments">
            <h3>关联附件</h3>
            <ul class="attachment-list">
              <li v-for="file in selected.attachments" :key="file.id">
                <span>{{ file.name }}</span>
                <el-button size="small" :disabled="!file.available" @click="openFile(selected.record_id!, file.id)">打开</el-button>
              </li>
            </ul>
          </div>
          <div v-if="recordLink || editableProgress(selected)" class="actions timeline-detail-actions">
            <a v-if="recordLink" :href="recordLink">{{ selected.record_kind === 'litigation' ? '查看诉讼仲裁' : '查看关联记录' }}</a>
            <el-button v-if="editableProgress(selected)" type="primary" size="small" plain @click="openForm(selected)">编辑</el-button>
          </div>
        </template>
        <el-empty v-else description="暂无记录可查看" :image-size="66" />
      </section>
    </div>
  </div>
</template>

<style scoped>
.timeline-workbench { container-type: inline-size; }
.timeline-layout {
  display: grid;
  grid-template-columns: minmax(0, 9fr) minmax(0, 11fr);
  align-items: start;
  gap: 16px;
}
.timeline-list-panel { container-type: inline-size; }
.timeline-toolbar { flex-wrap: wrap; }
.timeline-filter { width: 126px; }
.timeline-items { list-style: none; padding: 0; }
.timeline-entry {
  display: grid;
  grid-template-columns: 76px 16px minmax(0, 1fr);
  column-gap: 10px;
  padding-bottom: 12px;
}
.timeline-entry:last-child { padding-bottom: 0; }
.timeline-date {
  padding-top: 12px;
  color: var(--subtle);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  text-align: right;
  overflow-wrap: anywhere;
}
.timeline-marker { position: relative; }
.timeline-marker::before, .timeline-marker::after {
  content: '';
  position: absolute;
  left: 50%;
  transform: translateX(-50%);
}
.timeline-marker::before { top: 0; bottom: -12px; width: 1px; background: var(--stroke); }
.timeline-entry:first-child .timeline-marker::before { top: 20px; }
.timeline-entry:last-child .timeline-marker::before { bottom: auto; height: 20px; }
.timeline-entry:only-child .timeline-marker::before { display: none; }
.timeline-marker::after {
  top: 15px;
  width: 11px;
  height: 11px;
  border: 1px solid color-mix(in srgb, var(--timeline-color), var(--ink) 25%);
  border-radius: 50%;
  background: var(--timeline-color);
  box-shadow: 0 0 0 3px var(--surface);
}
.timeline-card {
  --card-bg: color-mix(in srgb, var(--timeline-color) 8%, var(--surface));
  --card-border: color-mix(in srgb, var(--timeline-color) 30%, var(--surface));
  position: relative;
  display: grid;
  gap: 4px;
  min-width: 0;
  padding: 10px 12px;
  border: 1px solid var(--card-border, var(--stroke));
  border-radius: 9px;
  background: var(--card-bg, var(--canvas));
  color: var(--ink);
  text-align: left;
  cursor: pointer;
  overflow-wrap: anywhere;
}
.timeline-card::before {
  content: '';
  position: absolute;
  top: 15px;
  left: -5px;
  width: 9px;
  height: 9px;
  border-left: inherit;
  border-bottom: inherit;
  background: inherit;
  transform: rotate(45deg);
}
.timeline-card:hover:not(:disabled), .timeline-card[aria-current='true'] {
  --card-bg: color-mix(in srgb, var(--timeline-color) 13%, var(--surface));
  --card-border: color-mix(in srgb, var(--timeline-color) 75%, var(--ink));
}
.timeline-card:disabled { cursor: default; }
.timeline-card-labels { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 8px; min-width: 0; }
.timeline-stage {
  padding: 2px 7px;
  border-radius: 4px;
  color: var(--ink);
  color: color-mix(in srgb, var(--timeline-color) 50%, var(--ink));
  background: var(--canvas);
  background: color-mix(in srgb, var(--timeline-color) 12%, var(--surface));
  font-size: 12px;
  font-weight: 650;
  overflow-wrap: anywhere;
}
.timeline-kind, .timeline-card-summary { color: var(--subtle); font-size: 12px; }
.timeline-card-summary { white-space: pre-wrap; }
.timeline-detail-panel {
  position: sticky;
  top: 16px;
  max-height: calc(100dvh - 32px);
  overflow: auto;
  scroll-margin-top: 16px;
}
.timeline-detail-panel :deep(.progress-form .selected-project) { display: none; }
.timeline-detail-header { display: grid; gap: 7px; overflow-wrap: anywhere; }
.timeline-detail-header h3 { font-size: 17px; }
.timeline-facts { grid-template-columns: repeat(auto-fit, minmax(min(100%, 125px), 1fr)); }
.timeline-detail-actions { padding-top: 12px; border-top: 1px solid var(--stroke); }
.timeline-attachments li > span { min-width: 0; }
.timeline-attachments .el-button { flex: none; }
.timeline-detail-panel .timeline-back { display: none; }

@container (max-width: 730px) {
  .timeline-layout { grid-template-columns: minmax(0, 1fr); }
  .timeline-layout:not(.timeline-detail-open) .timeline-detail-panel,
  .timeline-detail-open .timeline-list-panel { display: none; }
  .timeline-detail-open .timeline-detail-panel { position: static; max-height: none; overflow: visible; }
  .timeline-detail-panel .timeline-back { display: inline-flex; }
}
@container (max-width: 350px) {
  .timeline-entry { grid-template-columns: 16px minmax(0, 1fr); row-gap: 4px; }
  .timeline-date { grid-area: 1 / 2; padding-top: 0; text-align: left; }
  .timeline-marker { grid-area: 1 / 1 / 3 / 2; }
  .timeline-card { grid-area: 2 / 2; }
  .timeline-marker::after { top: 38px; }
  .timeline-entry:first-child .timeline-marker::before { top: 43px; }
  .timeline-entry:last-child .timeline-marker::before { height: 43px; }
}
</style>
