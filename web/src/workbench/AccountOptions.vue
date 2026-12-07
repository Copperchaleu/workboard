<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { accountRoot, optionKinds, optionLabels, type AccountOption, type AccountsData, type OptionKind } from '../work-account-types';
import { api, messageOf } from './client';

const open = defineModel<boolean>({required:true});
const props = defineProps<{data: AccountsData}>();
const emit = defineEmits<{changed: []}>();
const kind = ref<OptionKind>('subject');
const mode = ref<'list' | 'form' | 'delete'>('list');
const current = ref<AccountOption>();
const name = ref('');
const website = ref('');
const mobile = ref('');
const replacement = ref<number | null>(null);
const busy = ref(false);
const error = ref('');
const success = ref('');
const options = computed(() => props.data.options[kind.value]);
const label = computed(() => optionLabels[kind.value]);
const path = computed(() => `${accountRoot}/options/${kind.value}`);
const affected = computed(() => props.data.accounts.filter(account => account[`${kind.value}_id`] === current.value?.id).length);

function reset() {
  mode.value = 'list';
  current.value = undefined;
  error.value = '';
  success.value = '';
}
watch(open, visible => { if (visible) reset(); });
watch(kind, reset);
function begin(next: 'form' | 'delete', option?: AccountOption) {
  mode.value = next;
  current.value = option;
  name.value = option?.name ?? '';
  website.value = option?.website ?? '';
  mobile.value = option?.mobile_entry ?? '';
  replacement.value = null;
  error.value = '';
  success.value = '';
}
async function apply(run: () => Promise<unknown>, notice: string) {
  if (busy.value) return;
  busy.value = true;
  error.value = '';
  success.value = '';
  try {
    await run();
    mode.value = 'list';
    success.value = notice;
    emit('changed');
  } catch (reason) { error.value = messageOf(reason); }
  finally { busy.value = false; }
}
function save() {
  if (!name.value.trim()) return;
  const data = kind.value === 'platform'
    ? {name:name.value.trim(),website:website.value.trim(),mobile_entry:mobile.value.trim()}
    : {name:name.value.trim()};
  void apply(() => api(current.value ? `${path.value}/${current.value.id}` : path.value,
    {method:current.value ? 'PUT' : 'POST',data}), '选项已保存。');
}
function remove() {
  if (!current.value) return;
  const query = replacement.value ? `?replacement_id=${replacement.value}` : '';
  const target = `${path.value}/${current.value.id}${query}`;
  void apply(() => api(target, {method:'DELETE'}), '选项已删除。');
}
function importSubjects() {
  void apply(() => api(`${path.value}/import`, {method:'POST'}), '已导入工作台主体。');
}
</script>

<template>
  <el-drawer v-model="open" title="选项管理" size="min(100%, 570px)" :close-on-click-modal="false">
    <div class="stack" v-loading="busy">
      <el-alert v-if="error" type="error" :title="error" :closable="false" show-icon />
      <el-alert v-if="success" type="success" :title="success" :closable="false" show-icon />
      <template v-if="mode === 'list'">
        <el-radio-group v-model="kind" aria-label="选项类型">
          <el-radio-button v-for="key in optionKinds" :key="key" :value="key">{{ optionLabels[key] }}</el-radio-button>
        </el-radio-group>
        <div class="actions">
          <el-button type="primary" @click="begin('form')">新增{{ label }}</el-button>
          <el-button v-if="kind === 'subject'" @click="importSubjects">导入工作台主体</el-button>
        </div>
        <el-table :data="options" :empty-text="'暂无' + label" row-key="id">
          <el-table-column label="名称" min-width="190">
            <template #default="{row}">
              {{ row.name }}
              <div v-if="kind === 'platform'" class="muted">{{ [row.website,row.mobile_entry].filter(Boolean).join(' · ') }}</div>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="122">
            <template #default="{row}">
              <el-button link @click="begin('form',row as AccountOption)">编辑</el-button>
              <el-button type="danger" link @click="begin('delete',row as AccountOption)">删除</el-button>
            </template>
          </el-table-column>
        </el-table>
      </template>
      <el-form v-else-if="mode === 'form'" label-position="top" @submit.prevent="save">
        <el-form-item :label="label + '名称'" required><el-input v-model="name" :aria-label="label + '名称'" /></el-form-item>
        <template v-if="kind === 'platform'">
          <el-form-item label="网站入口"><el-input v-model="website" type="url" placeholder="https://" aria-label="网站入口" /></el-form-item>
          <el-form-item label="移动端入口"><el-input v-model="mobile" aria-label="移动端入口" /></el-form-item>
        </template>
        <el-button @click="reset">取消</el-button>
        <el-button type="primary" native-type="submit" :disabled="!name.trim()">保存选项</el-button>
      </el-form>
      <el-form v-else label-position="top" @submit.prevent="remove">
        <h3>删除{{ label }}「{{ current?.name }}」</h3>
        <p>{{ affected }} 项账号使用此{{ label }}。可选择替代项，或清空账号上的这一项。</p>
        <el-form-item :label="'替代' + label">
          <el-select v-model="replacement" :aria-label="'替代' + label" :placeholder="'清空账号上的' + label"
            :value-on-clear="null" clearable filterable class="field-control">
            <el-option v-for="item in options.filter(option => option.id !== current?.id)" :key="item.id" :value="item.id" :label="item.name" />
          </el-select>
        </el-form-item>
        <el-button @click="reset">取消</el-button>
        <el-button native-type="submit" type="danger">确认删除</el-button>
      </el-form>
    </div>
  </el-drawer>
</template>
