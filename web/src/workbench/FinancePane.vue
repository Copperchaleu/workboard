<script setup lang="ts">
import { Plus } from '@element-plus/icons-vue';
import { computed, onBeforeUnmount, reactive, ref, shallowRef, watch } from 'vue';
import TextField from './TextField.vue';
import { api, changed, confirmAction, fail, messageOf, newKey, revision, today } from './client';
import { labels, projectHref, recordTitle, type MatterKind, type Project, type RecordItem } from './types';

interface FollowUp {
  id: number; record_id: number | null; kind: MatterKind; title: string; record_number: string;
  started_at: string; ended_at: string | null;
}
interface Installment {
  id: number; title: string; amount: string; due_date: string | null; condition: string;
  contract_id: number | null;
  current_follow_up: FollowUp | null; follow_up_history: FollowUp[];
}
interface Receipt {
  id: number; received_date: string; amount: string; note: string; proof: string; legacy_event_id: number | null;
}
interface LegacyReceipt {
  event_id: number; record_id: number; record_kind: MatterKind; record_title: string;
  received_date: string; amount: string; note: string;
}
interface Finance {
  installments: Installment[]; receipts: Receipt[]; legacy_receipts: LegacyReceipt[];
  total_due: string; total_received: string; remaining_receivable: string;
}
type ReceiptEntry = (Receipt & {source:'registered'}) | (LegacyReceipt & {source:'legacy'});
type Dialog = {kind: 'installment'; row?: Installment; requestId: string}
  | {kind: 'receipt'; row?: Receipt; requestId: string}
  | {kind: 'follow-up'; row: Installment};

const props = defineProps<{project: Project; recordId?: number}>();
const finance = shallowRef<Finance>();
const loading = ref(false);
const loadError = ref('');
const saving = ref(false);
const dialog = shallowRef<Dialog>();
const installmentForm = reactive({title:'', amount:'', due_date:'', condition:''});
const receiptForm = reactive({received_date:'', amount:'', note:'', proof:''});
const followUpRecord = ref<number>();
const base = (projectId: number) => `/projects/${projectId}/finance`;
const matters = computed(() => props.project.records.filter(row => row.kind === 'collection' || row.kind === 'litigation'));
const contractTitles = computed(() => new Map(props.project.records
  .filter(row => row.kind === 'contract' || row.kind === 'archive')
  .map(row => [row.id, recordTitle(row)])));
const receiptEntries = computed(() => {
  const rows: ReceiptEntry[] = [
    ...(finance.value?.receipts ?? []).map(row => ({...row, source:'registered' as const})),
    ...(finance.value?.legacy_receipts ?? []).map(row => ({...row, source:'legacy' as const})),
  ];
  return rows.sort((left, right) => right.received_date.localeCompare(left.received_date));
});
const selectedId = (value: number | undefined) => typeof value === 'number' ? value : null;
const dialogOpen = computed({get: () => Boolean(dialog.value), set: (open) => { if (!open) dialog.value = undefined; }});
const dialogTitle = computed(() => {
  const value = dialog.value;
  if (value?.kind === 'follow-up') return `跟进应收款 · ${value.row.title}`;
  if (value?.kind === 'installment') return value.row ? '编辑应收分期' : '新增应收分期';
  if (value?.kind === 'receipt') return value.row ? '编辑到账' : '登记到账';
  return '';
});
const historicalReceipt = computed(() => dialog.value?.kind === 'receipt' && Boolean(dialog.value.row?.legacy_event_id));
const recordChoice = (row: RecordItem) => [labels[row.kind], recordTitle(row), row.contract_number].filter(Boolean).join(' · ');

function cents(value: string): bigint | null {
  const match = /^(\d+)(?:\.(\d+))?$/.exec(value.trim());
  if (!match || value.length > 64) return null;
  const fraction = (match[2] ?? '').replace(/0+$/, '');
  if (fraction.length > 6) return null;
  return BigInt(match[1]) * 1000000n + BigInt(fraction.padEnd(6, '0'));
}
const receiptReady = computed(() => Boolean(receiptForm.received_date && (cents(receiptForm.amount) ?? 0n) > 0n));

let loadController: AbortController | undefined;
async function reload() {
  loadController?.abort();
  const controller = new AbortController();
  loadController = controller;
  loading.value = true;
  loadError.value = '';
  try {
    const result = await api<Finance>(base(props.project.id), {signal:controller.signal});
    if (!controller.signal.aborted) finance.value = result;
  } catch (reason) {
    if (!controller.signal.aborted) loadError.value = messageOf(reason);
  } finally {
    if (loadController === controller) loading.value = false;
  }
}
watch(() => props.project.id, () => {
  finance.value = undefined;
  dialog.value = undefined;
  void reload();
}, {immediate:true});
watch(revision, () => { void reload(); });
onBeforeUnmount(() => loadController?.abort());

function editInstallment(row?: Installment) {
  Object.assign(installmentForm, {title:row?.title ?? '', amount:row?.amount ?? '', due_date:row?.due_date ?? '',
    condition:row?.condition ?? ''});
  dialog.value = {kind:'installment', row, requestId:newKey()};
}
function editReceipt(row?: Receipt) {
  Object.assign(receiptForm, {received_date:row?.received_date ?? today(),
    amount:row?.amount ?? '', note:row?.note ?? '', proof:row?.proof ?? ''});
  dialog.value = {kind:'receipt', row, requestId:newKey()};
}
function editFollowUp(row: Installment) {
  followUpRecord.value = row.current_follow_up?.record_id
    ?? (matters.value.some(item => item.id === props.recordId) ? props.recordId : undefined);
  dialog.value = {kind:'follow-up', row};
}
async function mutate(path: string, method: string, data?: unknown) {
  if (saving.value) return;
  saving.value = true;
  const projectId = props.project.id;
  try {
    const result = await api<Finance>(base(projectId) + path, {method, data});
    if (props.project.id === projectId) {
      loadController?.abort();
      loading.value = false;
      loadError.value = '';
      finance.value = result;
      dialog.value = undefined;
    }
    await changed();
  } catch (reason) { fail(reason); }
  finally { saving.value = false; }
}
function save() {
  const value = dialog.value;
  if (value?.kind === 'installment') {
    if (!installmentForm.title.trim() || (cents(installmentForm.amount) ?? 0n) <= 0n) return;
    const data = {...installmentForm, due_date:installmentForm.due_date || null};
    if (value.row) return mutate(`/installments/${value.row.id}`, 'PUT', data);
    return mutate('/installments', 'POST', {...data, request_id:value.requestId});
  }
  if (value?.kind === 'receipt') {
    if (!receiptReady.value) return;
    if (value.row) return mutate(`/receipts/${value.row.id}`, 'PUT', {...receiptForm});
    return mutate('/receipts', 'POST', {...receiptForm, request_id:value.requestId});
  }
  if (value?.kind === 'follow-up') {
    return mutate(`/installments/${value.row.id}/follow-up`, 'PUT', {record_id:selectedId(followUpRecord.value)});
  }
}
async function remove(path: string, prompt: string) {
  const projectId = props.project.id;
  if (!await confirmAction(prompt) || props.project.id !== projectId) return;
  await mutate(path, 'DELETE');
}
</script>

<template>
  <section class="finance-pane stack" aria-label="应收与回款">
    <div class="panel-title finance-heading">
      <h2>应收与回款</h2>
      <div class="actions">
        <el-button :icon="Plus" :disabled="!finance || saving" @click="editInstallment()">新增应收分期</el-button>
        <el-button type="primary" :icon="Plus" :disabled="!finance || saving" @click="editReceipt()">登记到账</el-button>
      </div>
    </div>

    <el-alert v-if="loadError" type="error" :closable="false" :title="loadError" show-icon />
    <div v-if="loadError"><el-button size="small" :loading="loading" @click="reload">重新加载</el-button></div>
    <el-skeleton v-if="loading && !finance" :rows="3" animated />
    <template v-if="finance">
      <dl class="metric-grid finance-metrics">
        <div><dt>应收合计</dt><dd>{{ finance.total_due }} <small>万元</small></dd></div>
        <div class="finance-received"><dt>已回款</dt><dd>{{ finance.total_received }} <small>万元</small></dd></div>
        <div class="finance-remaining"><dt>剩余应收</dt><dd>{{ finance.remaining_receivable }} <small>万元</small></dd></div>
      </dl>

      <section aria-label="应收分期" class="finance-section">
        <h3>应收分期</h3>
        <div v-if="finance.installments.length" class="table-wrap finance-scroll">
          <table class="finance-table">
            <thead><tr><th scope="col">分期</th><th scope="col">到期日</th><th scope="col">应收</th>
              <th scope="col">当前跟进</th><th scope="col">操作</th></tr></thead>
            <tbody>
              <tr v-for="row in finance.installments" :key="row.id" :class="{'finance-active':recordId && row.current_follow_up?.record_id === recordId}">
                <th scope="row"><strong>{{ row.title }}</strong>
                  <small v-if="row.contract_id" class="muted">{{ contractTitles.get(row.contract_id) }}</small>
                  <small v-if="row.condition" class="muted finance-text">{{ row.condition }}</small></th>
                <td class="finance-money">
                  <time v-if="row.due_date" :datetime="row.due_date">{{ row.due_date }}</time><span v-else>—</span>
                  <small v-if="row.due_date && row.due_date <= today()" class="muted">已到期</small>
                </td>
                <td class="finance-money">{{ row.amount }}</td>
                <td><template v-if="row.current_follow_up">
                  <a v-if="row.current_follow_up.record_id" :href="projectHref(project.id, row.current_follow_up.kind, 'projects', row.current_follow_up.record_id)">{{ row.current_follow_up.title }}</a>
                  <span v-else>{{ row.current_follow_up.title }}</span>
                  <small class="muted">{{ labels[row.current_follow_up.kind] }}</small>
                </template><span v-else class="muted">—</span></td>
                <td><div class="actions finance-row-actions">
                  <el-button link type="primary" :disabled="saving" @click="editFollowUp(row)">跟进</el-button>
                  <el-button link type="primary" :disabled="saving" @click="editInstallment(row)">编辑</el-button>
                  <el-button link type="danger" :disabled="saving" @click="remove(`/installments/${row.id}`, `删除应收分期「${row.title}」？`)">删除</el-button>
                </div></td>
              </tr>
            </tbody>
          </table>
        </div>
        <p v-else class="muted finance-empty">还没有应收分期。可按合同的付款节点新增分期。</p>
      </section>

      <section aria-label="到账记录" class="finance-section">
        <h3>到账记录</h3>
        <div v-if="receiptEntries.length" class="table-wrap finance-scroll">
          <table class="finance-table">
            <thead><tr><th scope="col">到账日期</th><th scope="col">实收</th><th scope="col">凭证</th><th scope="col">操作</th></tr></thead>
            <tbody>
              <tr v-for="row in receiptEntries" :key="row.source === 'registered' ? 'receipt-' + row.id : 'event-' + row.event_id"
                :class="{'finance-active':row.source === 'legacy' && row.record_id === recordId}">
                <th scope="row">
                  <time :datetime="row.received_date">{{ row.received_date }}</time>
                  <small v-if="row.source === 'legacy'" class="muted">{{ row.record_title }}</small>
                  <small v-else-if="row.legacy_event_id" class="muted">历史收款</small>
                  <small v-if="row.note" class="muted finance-text">{{ row.note }}</small>
                </th>
                <td class="finance-money">{{ row.amount }}</td>
                <td class="finance-text">{{ row.source === 'registered' && row.proof ? row.proof : '—' }}</td>
                <td>
                  <div v-if="row.source === 'registered'" class="actions finance-row-actions">
                    <el-button link type="primary" :disabled="saving" @click="editReceipt(row)">编辑</el-button>
                    <el-button link type="danger" :disabled="saving"
                      @click="remove(`/receipts/${row.id}`, row.legacy_event_id ? '删除此到账登记？原台账中的收款记录会保留。' : '删除此到账记录？')">删除</el-button>
                  </div>
                  <a v-else :href="projectHref(project.id, row.record_kind, 'projects', row.record_id)">查看原记录</a>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <p v-else class="muted finance-empty">还没有到账记录。</p>
      </section>

    </template>

    <el-dialog v-model="dialogOpen" :title="dialogTitle" width="min(620px, calc(100vw - 32px))" append-to-body
      :close-on-click-modal="false" :close-on-press-escape="!saving" :show-close="!saving">
      <el-form v-if="dialog?.kind === 'installment'" label-position="top" class="form-grid" :disabled="saving" @submit.prevent="save">
        <el-form-item label="分期名称" required class="span-all">
          <TextField v-model="installmentForm.title" label="分期名称" placeholder="如：首付款、进度款、尾款" :maxlength="200" />
        </el-form-item>
        <el-form-item label="应收金额（万元）" required>
          <el-input v-model="installmentForm.amount" inputmode="decimal" aria-label="应收金额（万元）" maxlength="64" />
          <small v-if="installmentForm.amount && (cents(installmentForm.amount) ?? 0n) <= 0n" class="finance-invalid">请输入大于零的金额，最多六位有效小数。</small>
        </el-form-item>
        <el-form-item label="到期日">
          <el-date-picker v-model="installmentForm.due_date" value-format="YYYY-MM-DD" aria-label="到期日" class="field-control" />
        </el-form-item>
        <el-form-item label="付款条件" class="span-all">
          <el-input v-model="installmentForm.condition" type="textarea" :rows="2" :maxlength="10000" aria-label="付款条件" placeholder="如：验收合格后支付" />
        </el-form-item>
      </el-form>
      <el-form v-else-if="dialog?.kind === 'receipt'" label-position="top" class="form-grid" :disabled="saving" @submit.prevent="save">
        <p v-if="historicalReceipt" class="muted span-all">这笔历史收款沿用原记录的到账日期和金额。</p>
        <el-form-item label="到账日期" required>
          <el-date-picker v-model="receiptForm.received_date" :disabled="historicalReceipt" value-format="YYYY-MM-DD" aria-label="到账日期" class="field-control" />
        </el-form-item>
        <el-form-item label="实收金额（万元）" required>
          <el-input v-model="receiptForm.amount" :disabled="historicalReceipt" inputmode="decimal" aria-label="实收金额（万元）" maxlength="64" />
          <small v-if="receiptForm.amount && (cents(receiptForm.amount) ?? 0n) <= 0n" class="finance-invalid">请输入大于零的金额，最多六位有效小数。</small>
        </el-form-item>
        <el-form-item label="凭证位置或编号" class="span-all">
          <el-input v-model="receiptForm.proof" :maxlength="10000" aria-label="凭证位置或编号" placeholder="如：银行回单号或档案文件名" />
        </el-form-item>
        <el-form-item label="备注" class="span-all">
          <el-input v-model="receiptForm.note" type="textarea" :rows="2" :maxlength="10000" aria-label="到账备注" />
        </el-form-item>
      </el-form>
      <el-form v-else-if="dialog?.kind === 'follow-up'" label-position="top" class="form-grid" :disabled="saving" @submit.prevent="save">
        <el-form-item label="当前跟进事项" class="span-all">
          <el-select v-model="followUpRecord" clearable filterable placeholder="选择法务催款或诉讼仲裁记录" aria-label="当前跟进事项" class="field-control">
            <el-option v-for="row in matters" :key="row.id" :label="recordChoice(row)" :value="row.id" />
          </el-select>
        </el-form-item>
        <p v-if="!matters.length" class="muted span-all">此项目还没有关联的法务催款或诉讼仲裁记录。</p>
        <p v-else-if="dialog.row.current_follow_up" class="muted span-all">更换或清空当前事项后，原事项会保留在跟进历史中。</p>
        <div v-if="dialog.row.follow_up_history.length" class="span-all">
          <strong>跟进历史</strong>
          <ol class="finance-history">
            <li v-for="row in dialog.row.follow_up_history" :key="row.id">
              <span>{{ labels[row.kind] }} · {{ row.title }}</span>
              <small class="muted">{{ row.started_at.slice(0,10) }} 至 {{ row.ended_at?.slice(0,10) }}</small>
            </li>
          </ol>
        </div>
      </el-form>
      <template #footer>
        <el-button :disabled="saving" @click="dialogOpen = false">取消</el-button>
        <el-button type="primary" :loading="saving" :disabled="dialog?.kind === 'installment'
          ? !installmentForm.title.trim() || (cents(installmentForm.amount) ?? 0n) <= 0n
          : dialog?.kind === 'receipt' ? !receiptReady : !matters.length && !dialog?.row.current_follow_up"
          @click="save">保存{{ dialog?.kind === 'receipt' ? '到账' : '' }}</el-button>
      </template>
    </el-dialog>
  </section>
</template>

<style scoped>
.finance-pane { min-width: 0; }
.finance-heading { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 10px; }
.finance-heading h2, .finance-section h3 { margin: 0; }
.finance-section h3 { font-size: 1rem; margin-bottom: 10px; }
.finance-metrics { display: grid; grid-template-columns: repeat(auto-fit,minmax(120px,1fr)); gap: 10px; margin: 0; }
.finance-metrics > div { border: 1px solid var(--el-border-color-light); border-radius: 8px; padding: 12px; }
.finance-metrics dt { font-size: 0.8125rem; color: var(--el-text-color-secondary); }
.finance-metrics dd { margin: 4px 0 0; font-weight: 700; font-size: 1.45rem; font-variant-numeric:tabular-nums; overflow-wrap: anywhere; }
.finance-received dd { color:var(--teal); }
.finance-remaining dd { color:#925b10; }
.finance-metrics small { font-weight: 400; font-size: 0.75rem; }
.finance-scroll { overflow-x: auto; }
.finance-table { border-collapse: collapse; width: 100%; font-size: 0.875rem; }
.finance-table th, .finance-table td { text-align: left; padding: 9px 10px; border-bottom: 1px solid var(--el-border-color-lighter); vertical-align: top; }
.finance-table thead th { background: var(--table-head); white-space: nowrap; font-size:12px; color:var(--subtle); }
.finance-table tbody th { font-weight: 500; min-width: 100px; }
.finance-table small { display: block; margin-top: 4px; }
.finance-table .finance-active { background: var(--el-color-primary-light-9); }
.finance-invalid { color: var(--el-color-danger-dark-2); }
.finance-money { font-variant-numeric: tabular-nums; white-space: nowrap; }
.finance-text { overflow-wrap: anywhere; white-space: pre-wrap; }
.finance-row-actions { display: flex; flex-wrap: wrap; gap: 6px 10px; min-width: 88px; }
.finance-row-actions .el-button { margin-left: 0; }
.finance-empty { border: 1px dashed var(--el-border-color); padding: 12px; border-radius: 8px; margin: 0; }
.finance-history { margin: 8px 0 0; padding-left: 20px; }
.finance-history li { margin-bottom: 6px; }
.finance-history small { display: block; }
</style>
