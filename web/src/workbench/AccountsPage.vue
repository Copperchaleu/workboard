<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, shallowRef, watch } from 'vue';
import { Plus, Search, Setting } from '@element-plus/icons-vue';
import {
  accountRoot, assignedOption, channelLabels, optionKinds, optionLabels, secretLabels, statuses, websiteHref,
  type AccountsData, type AccountPath, type AccountStatus, type OptionKind, type SecretField, type WorkAccount,
} from '../work-account-types';
import AccountOptions from './AccountOptions.vue';
import ContactDial from './ContactDial.vue';
import { api, confirmAction, fail, messageOf, newKey, settings } from './client';
import TextField from './TextField.vue';

type PathDraft = AccountPath & Partial<Record<SecretField, string>>;
type FilterKind = OptionKind | 'status';
const defaults = {subject:'', platform:'', category:'', status:'', q:''};
const filters = reactive({...defaults});
const data = shallowRef<AccountsData | null>(null);
const error = ref('');
const loading = ref(false);
const busy = ref(false);
const accountId = ref<number | null>(null);
const detailOpen = ref(false);
const editorOpen = ref(false);
const optionsOpen = ref(false);
const account = computed(() => data.value?.accounts.find(item => item.id === accountId.value));
const base = reactive({
  title:'', subject_id:null as number | null, platform_id:null as number | null, category_id:null as number | null,
  purpose:'', contact_name:'', contact_info:'', notes:'', status:'incomplete' as AccountStatus,
});
const paths = ref<PathDraft[]>([]);
const secretFields: SecretField[] = ['password', 'pin'];
const revealed = reactive<Record<string,string>>({});
const pendingSecrets = reactive(new Set<string>());
let loadAbort: AbortController | undefined;
let revealAbort = new AbortController();

function clearReveals() {
  revealAbort.abort();
  revealAbort = new AbortController();
  pendingSecrets.clear();
  Object.keys(revealed).forEach(key => delete revealed[key]);
}
onBeforeUnmount(() => {
  loadAbort?.abort();
  revealAbort.abort();
});
watch(detailOpen, visible => { if (!visible) clearReveals(); });
watch(editorOpen, visible => { if (!visible) paths.value = []; }, {flush:'sync'});
async function load() {
  loadAbort?.abort();
  const request = new AbortController();
  loadAbort = request;
  loading.value = true;
  error.value = '';
  try {
    const list = await api<AccountsData>(accountRoot, {signal:request.signal});
    data.value = list;
    for (const kind of optionKinds) {
      if (filters[kind] !== 'none' && !list.options[kind].some(option => String(option.id) === filters[kind])) filters[kind] = '';
    }
  } catch (reason) {
    if (!request.signal.aborted) error.value = messageOf(reason);
  } finally {
    if (loadAbort === request) loading.value = false;
  }
}
watch(() => Boolean(settings.value), ready => { if (ready) void load(); }, {immediate:true});

function option(item: WorkAccount, kind: OptionKind) {
  return data.value ? assignedOption(item, data.value.options, kind) : undefined;
}
const platform = computed(() => account.value ? option(account.value, 'platform') : undefined);
const rows = computed(() => {
  const query = filters.q.trim().toLocaleLowerCase();
  return data.value?.accounts.filter(item => {
    if (filters.status && filters.status !== item.status) return false;
    if (optionKinds.some(kind => filters[kind] && filters[kind] !== String(item[`${kind}_id`] ?? 'none'))) return false;
    if (!query) return true;
    const words = [item.title, item.purpose, item.contact_name, item.contact_info, item.notes, statuses[item.status],
      ...optionKinds.map(kind => option(item,kind)?.name), option(item,'platform')?.mobile_entry,
      ...item.paths.flatMap(path => [channelLabels[path.channel], path.identity, path.method, path.username,
        path.agent_name, path.contact_name, path.contact_info, path.notes])];
    return words.some(word => word?.toLocaleLowerCase().includes(query));
  }) ?? [];
});
const displayedRows = computed(() => rows.value.map(row => {
  const platform = option(row,'platform');
  return {id:row.id, title:row.title, purpose:row.purpose, status:statuses[row.status],
    subject:option(row,'subject')?.name, category:option(row,'category')?.name,
    platform:platform?.name, website:websiteHref(platform?.website),
    channels:[...new Set(row.paths.map(path => channelLabels[path.channel]))].join('、')};
}));
const filtered = computed(() => Object.values(filters).some(Boolean));
function filter(kind: FilterKind, value: string | null | undefined) { filters[kind] = value ?? ''; }
function view(id: number) {
  clearReveals();
  accountId.value = id;
  detailOpen.value = true;
}
function freshPath(): PathDraft {
  return {
    id:newKey(), channel:'self', identity:'', method:'', username:'', agent_name:'',
    contact_name:'', contact_info:'', notes:'', has_password:false, has_pin:false,
  };
}
function edit(item?: WorkAccount) {
  clearReveals();
  accountId.value = item?.id ?? null;
  Object.assign(base, {
    title:item?.title ?? '', subject_id:item?.subject_id ?? null, platform_id:item?.platform_id ?? null,
    category_id:item?.category_id ?? null, purpose:item?.purpose ?? '', contact_name:item?.contact_name ?? '',
    contact_info:item?.contact_info ?? '', notes:item?.notes ?? '', status:item?.status ?? 'incomplete',
  });
  paths.value = item ? item.paths.map(path => ({...path})) : [freshPath()];
  detailOpen.value = false;
  editorOpen.value = true;
}
function setOption(kind: OptionKind, value: number | null | undefined) { base[`${kind}_id`] = value ?? null; }
function secretIsStored(path: AccountPath, field: SecretField) {
  return field === 'password' ? path.has_password : path.has_pin;
}
function secretKey(path: AccountPath, field: SecretField) { return path.id + '/' + field; }
async function toggleSecret(path: AccountPath, field: SecretField) {
  const key = secretKey(path,field);
  if (revealed[key] !== undefined) { delete revealed[key]; return; }
  const id = accountId.value;
  if (!id || pendingSecrets.has(key)) return;
  const {signal} = revealAbort;
  pendingSecrets.add(key);
  try {
    const result = await api<{value:string}>(`${accountRoot}/${id}/reveal`, {data:{path_id:path.id,field},signal});
    if (!signal.aborted) revealed[key] = result.value;
  } catch (reason) { if (!signal.aborted) fail(reason); }
  finally { if (!signal.aborted) pendingSecrets.delete(key); }
}
async function save() {
  if (busy.value || !base.title.trim()) return;
  busy.value = true;
  try {
    const existing = new Set(account.value?.paths.map(path => path.id));
    const registered = paths.value.filter(path => existing.has(path.id) || path.channel === 'agent'
      || path.password || path.pin || [path.identity,path.method,path.username,path.agent_name,path.contact_name,
        path.contact_info,path.notes].some(value => value.trim()));
    const result = await api<WorkAccount>(accountId.value ? `${accountRoot}/${accountId.value}` : accountRoot, {
      method:accountId.value ? 'PUT' : 'POST',
      data:{...base,paths:registered.map(({has_password,has_pin,...path}) => path)},
    });
    if (data.value) {
      data.value = {...data.value,accounts:[result,...data.value.accounts.filter(item => item.id !== result.id)]};
    }
    editorOpen.value = false;
    view(result.id);
  } catch (reason) { fail(reason); }
  finally { busy.value = false; }
}
async function remove() {
  const item = account.value;
  if (!item || busy.value || !await confirmAction(`删除“${item.title}”及全部办理路径和凭据？`)) return;
  busy.value = true;
  try {
    await api(`${accountRoot}/${item.id}`, {method:'DELETE'});
    if (data.value) data.value = {...data.value,accounts:data.value.accounts.filter(row => row.id !== item.id)};
    detailOpen.value = false;
  } catch (reason) { fail(reason); }
  finally { busy.value = false; }
}
</script>

<template>
  <section class="panel stack" aria-label="工作账号" v-loading="loading">
    <header class="panel-title">
      <h2>账号列表</h2>
      <div class="actions">
        <el-button :icon="Setting" :disabled="!data" @click="optionsOpen = true">选项管理</el-button>
        <el-button type="primary" :icon="Plus" :disabled="!data" @click="edit()">新增账号</el-button>
      </div>
    </header>
    <el-alert v-if="error" type="error" :title="error" :closable="false" show-icon />
    <div v-if="error"><el-button link @click="load">重新读取</el-button></div>
    <div class="account-filters">
      <el-input v-model="filters.q" :prefix-icon="Search" aria-label="搜索工作账号" placeholder="搜索事项、用途或联系人" clearable />
      <el-select v-for="kind in optionKinds" :key="kind" :model-value="filters[kind]" clearable
        :aria-label="'按' + optionLabels[kind] + '筛选'" :placeholder="'全部' + optionLabels[kind]" @update:model-value="filter(kind,$event)">
        <el-option value="none" :label="'未指定' + optionLabels[kind]" />
        <el-option v-for="item in data?.options[kind]" :key="item.id" :value="String(item.id)" :label="item.name" />
      </el-select>
      <el-select :model-value="filters.status" aria-label="核验状态筛选" placeholder="全部状态" clearable @update:model-value="filter('status',$event)">
        <el-option v-for="(label,key) in statuses" :key="key" :value="key" :label="label" />
      </el-select>
      <el-button v-if="filtered" link @click="Object.assign(filters,defaults)">清空筛选</el-button>
    </div>
    <el-table :data="displayedRows" :empty-text="filtered ? '没有匹配的账号' : '暂无工作账号'" row-key="id">
      <el-table-column label="事项名称" min-width="180">
        <template #default="{row}">
          <el-button type="primary" link @click="view(row.id)">{{ row.title }}</el-button>
          <div v-if="row.purpose" class="muted">{{ row.purpose }}</div>
        </template>
      </el-table-column>
      <el-table-column label="主体" min-width="125">
        <template #default="{row}">{{ row.subject || '未指定' }}</template>
      </el-table-column>
      <el-table-column label="平台 / 分类" min-width="165">
        <template #default="{row}">
          <a v-if="row.website" :href="row.website" target="_blank" rel="noopener noreferrer">{{ row.platform }}</a>
          <template v-else>{{ row.platform }}</template>
          {{ row.platform && row.category ? ' / ' : '' }}{{ row.category }}
          <template v-if="!row.platform && !row.category">未指定</template>
        </template>
      </el-table-column>
      <el-table-column label="办理渠道" min-width="112">
        <template #default="{row}">{{ row.channels || '未登记' }}</template>
      </el-table-column>
      <el-table-column label="核验状态" min-width="112">
        <template #default="{row}"><el-tag effect="plain">{{ row.status }}</el-tag></template>
      </el-table-column>
    </el-table>
  </section>

  <el-drawer v-model="detailOpen" :title="account?.title || '工作账号'" size="min(100%, 640px)">
    <div v-if="account" class="stack">
      <dl class="account-fields">
        <div v-for="kind in optionKinds" :key="kind"><dt>{{ optionLabels[kind] }}</dt><dd>{{ option(account,kind)?.name || '未指定' }}</dd></div>
        <div><dt>核验状态</dt><dd>{{ statuses[account.status] }}</dd></div>
        <div v-if="platform?.website"><dt>网站入口</dt><dd>
          <a :href="websiteHref(platform.website)" target="_blank" rel="noopener noreferrer">{{ platform.website }}</a>
        </dd></div>
        <div v-if="platform?.mobile_entry"><dt>移动端入口</dt><dd>{{ platform.mobile_entry }}</dd></div>
        <div v-if="account.purpose"><dt>用途</dt><dd>{{ account.purpose }}</dd></div>
        <div v-if="account.contact_name"><dt>经办人</dt><dd>{{ account.contact_name }}</dd></div>
        <div v-if="account.contact_info"><dt>联系方式</dt><dd>{{ account.contact_info }}
          <ContactDial :value="account.contact_info" label="联系方式" />
        </dd></div>
        <div v-if="account.notes"><dt>备注</dt><dd>{{ account.notes }}</dd></div>
      </dl>
      <h3>办理路径</h3>
      <p v-if="!account.paths.length" class="muted">尚未登记办理路径。</p>
      <section v-for="path in account.paths" :key="path.id" class="panel">
        <h4>{{ channelLabels[path.channel] }}{{ path.agent_name ? ' · ' + path.agent_name : '' }}</h4>
        <dl class="account-fields">
          <div v-if="path.identity"><dt>登录身份</dt><dd>{{ path.identity }}</dd></div>
          <div v-if="path.method"><dt>登录方式</dt><dd>{{ path.method }}</dd></div>
          <div v-if="path.username"><dt>账号</dt><dd>{{ path.username }}</dd></div>
          <div v-for="field in secretFields" :key="field">
            <dt>{{ secretLabels[field] }}</dt>
            <dd v-if="secretIsStored(path,field)" class="actions">
              <code>{{ revealed[secretKey(path,field)] ?? '••••••••' }}</code>
              <el-button link :loading="pendingSecrets.has(secretKey(path,field))" @click="toggleSecret(path,field)">
                {{ (revealed[secretKey(path,field)] === undefined ? '显示' : '隐藏') + secretLabels[field] }}
              </el-button>
            </dd>
            <dd v-else>未填写</dd>
          </div>
          <div v-if="path.contact_name"><dt>路径联系人</dt><dd>{{ path.contact_name }}</dd></div>
          <div v-if="path.contact_info"><dt>路径联系方式</dt><dd>{{ path.contact_info }}
            <ContactDial :value="path.contact_info" label="路径联系方式" />
          </dd></div>
          <div v-if="path.notes"><dt>路径备注</dt><dd>{{ path.notes }}</dd></div>
        </dl>
      </section>
    </div>
    <template #footer>
      <el-button type="danger" plain :loading="busy" @click="remove">删除账号</el-button>
      <el-button type="primary" :disabled="!account || busy" @click="edit(account)">编辑账号</el-button>
    </template>
  </el-drawer>

  <el-drawer v-model="editorOpen" :title="accountId ? '编辑账号' : '新增账号'" size="min(100%, 740px)"
    :close-on-click-modal="false">
    <el-form label-position="top" autocomplete="off" :disabled="busy" @submit.prevent="save">
      <div class="form-grid">
        <el-form-item label="事项名称" required class="span-all"><el-input v-model="base.title" aria-label="事项名称" /></el-form-item>
        <el-form-item v-for="kind in optionKinds" :key="kind" :label="optionLabels[kind]">
          <el-select :model-value="base[`${kind}_id`]" :aria-label="optionLabels[kind]" placeholder="未指定" clearable filterable
            :value-on-clear="null" class="field-control" @update:model-value="setOption(kind,$event)">
            <el-option v-for="item in data?.options[kind]" :key="item.id" :label="item.name" :value="item.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="核验状态">
          <el-select v-model="base.status" aria-label="核验状态" class="field-control">
            <el-option v-for="(label,key) in statuses" :key="key" :value="key" :label="label" />
          </el-select>
        </el-form-item>
        <el-form-item label="用途" class="span-all"><el-input v-model="base.purpose" aria-label="用途" type="textarea" /></el-form-item>
        <el-form-item label="经办人"><el-input v-model="base.contact_name" aria-label="经办人" /></el-form-item>
        <el-form-item label="联系方式"><el-input v-model="base.contact_info" aria-label="联系方式" /></el-form-item>
        <el-form-item label="备注" class="span-all"><el-input v-model="base.notes" aria-label="备注" type="textarea" /></el-form-item>
      </div>
      <div class="actions"><h3>办理路径</h3><el-button @click="paths.push(freshPath())">添加办理路径</el-button></div>
      <div v-for="(path,index) in paths" :key="path.id" class="panel account-path-form">
        <div class="panel-title">
          <h4>办理路径 {{ index + 1 }}</h4>
          <el-button type="danger" link @click="paths.splice(index,1)">移除路径</el-button>
        </div>
        <div class="form-grid">
          <el-form-item label="办理渠道">
            <el-select v-model="path.channel" aria-label="办理渠道" class="field-control">
              <el-option v-for="(label,key) in channelLabels" :key="key" :value="key" :label="label" />
            </el-select>
          </el-form-item>
          <el-form-item v-if="path.channel === 'agent' || path.agent_name" label="代理机构">
            <el-input v-model="path.agent_name" aria-label="代理机构" />
          </el-form-item>
          <el-form-item label="登录身份"><TextField v-model="path.identity" label="登录身份" :choices="['法人','自然人']" /></el-form-item>
          <el-form-item label="登录方式"><TextField v-model="path.method" label="登录方式" :choices="['账号密码','电子营业执照','手机号注册']" /></el-form-item>
          <el-form-item label="账号"><el-input v-model="path.username" aria-label="账号" autocomplete="off" /></el-form-item>
          <el-form-item v-for="field in secretFields" :key="field" :label="secretLabels[field]">
            <el-input :model-value="path[field] ?? ''" :aria-label="secretLabels[field]" type="password" autocomplete="new-password"
              :disabled="secretIsStored(path,field) && path[field] === ''"
              :placeholder="secretIsStored(path,field) ? '已保存，留空保留原值' : ''" @update:model-value="path[field] = $event || undefined" />
            <el-checkbox v-if="secretIsStored(path,field)" :model-value="path[field] === ''" @change="path[field] = $event ? '' : undefined">
              清除已存{{ secretLabels[field] }}
            </el-checkbox>
          </el-form-item>
          <el-form-item label="路径联系人"><el-input v-model="path.contact_name" aria-label="路径联系人" /></el-form-item>
          <el-form-item label="路径联系方式"><el-input v-model="path.contact_info" aria-label="路径联系方式" /></el-form-item>
          <el-form-item label="路径备注" class="span-all"><el-input v-model="path.notes" aria-label="路径备注" type="textarea" /></el-form-item>
        </div>
      </div>
    </el-form>
    <template #footer>
      <el-button :disabled="busy" @click="editorOpen = false; if (account) view(account.id)">取消</el-button>
      <el-button type="primary" :loading="busy" :disabled="!base.title.trim()" @click="save">保存账号</el-button>
    </template>
  </el-drawer>

  <AccountOptions v-if="data" v-model="optionsOpen" :data="data" @changed="load" />
</template>

<style scoped>
.account-filters { display: flex; align-items: center; flex-wrap: wrap; gap: 9px; }
.account-filters > .el-input { flex: 2 1 210px; min-width: 0; }
.account-filters > .el-select { flex: 1 1 114px; min-width: 0; }
.account-fields { display: grid; grid-template-columns: repeat(auto-fit,minmax(170px,1fr)); gap: 12px 18px; margin: 0; }
.account-fields dt { color: var(--el-text-color-secondary); font-size: .875rem; }
.account-fields dd { margin: 3px 0 0; white-space: pre-wrap; overflow-wrap: anywhere; }
.account-fields dd a { margin-right: 8px; }
.account-path-form { margin: 12px 0; }
h4 { margin: 0 0 10px; }
@media (max-width: 480px) { .account-filters > .el-input { flex-basis: 100%; } }
</style>
