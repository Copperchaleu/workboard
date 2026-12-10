<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue';
import { Search } from '@element-plus/icons-vue';
import { ElCheckboxGroup, ElLink } from 'element-plus';
import { api, ApiError, messageOf } from './client';
import { companyFields, stamp, type RegistryEntity } from './registry';

type Candidate = {name:string;credit_code:string;status:string;legal_person:string;external_id:string};
type Lookup = 'registration'|'shareholders'|'changes';
type Registration = Partial<RegistryEntity> & {legal_person?:string};
type ReferenceTable = {source:string;rows:Record<string,string>[]};
type LookupResult = {queried_at:string;items?:Candidate[];registration?:Registration;tables?:ReferenceTable[];has_more?:boolean};
const open=defineModel<boolean>({required:true});
const props=defineProps<{entity?:RegistryEntity}>();
const emit=defineEmits<{use:[fields:Partial<RegistryEntity>,when:string]}>();
const keyword=ref('');
const searched=ref(false);
const items=ref<Candidate[]>([]);
const candidate=ref<Candidate>();
const tab=ref<Lookup>('registration');
const result=reactive<Partial<Record<Lookup,LookupResult>>>({});
const pages=reactive({registration:1,shareholders:1,changes:1});
const chosen=ref<(keyof RegistryEntity)[]>([]);
const installed=ref<boolean>();
const busy=ref(false);
const error=ref('');
const needsAuth=ref(false);
const authorization=ref<{url:string;code:string}>();
const captions:Record<Lookup,string>={registration:'工商登记',shareholders:'股东信息',changes:'历史变更'};
const fields=[{key:'name' as const,label:'公司名称'},...companyFields.map(field=>field.key==='registered_capital' ? {...field,label:'注册资本'} : field),
  {key:'aliases' as const,label:'曾用名'}];
const registration=computed(() => result.registration?.registration ?? {});
const registrationRows=computed(() => fields.filter(field => {
  const value=registration.value[field.key];
  return Array.isArray(value) ? value.length>0 : Boolean(value);
}));
const anchorMatches=computed(() => {
  const target=props.entity;
  const entry=candidate.value;
  if (!target) return true;
  if (!entry) return false;
  const code=registration.value.credit_code || entry.credit_code;
  if (target.credit_code && code) return target.credit_code === code;
  return [target.name,...(target.aliases ?? [])].includes(registration.value.name || entry.name);
});
const companyUrl=computed(() => {
  const id=candidate.value?.external_id;
  return id && /^\d+$/.test(id) ? 'https://www.tianyancha.com/company/'+id : undefined;
});

function clearDetails() {
  for (const key of Object.keys(captions) as Lookup[]) { delete result[key]; pages[key]=1; }
  chosen.value=[];
  tab.value='registration';
}
watch(open, async visible => {
  if (!visible) return;
  keyword.value=props.entity?.credit_code || props.entity?.name || '';
  items.value=[]; candidate.value=undefined; searched.value=false; error.value=''; needsAuth.value=false;
  authorization.value=undefined;
  clearDetails();
  installed.value=undefined;
  try { installed.value=(await api<{installed:boolean}>('/registry/tianyan/status')).installed; }
  catch (reason) { error.value=messageOf(reason); }
}, {immediate:true});

async function run(work:()=>Promise<void>) {
  if (busy.value) return;
  busy.value=true;
  error.value='';
  try { await work(); }
  catch (reason) {
    error.value=messageOf(reason);
    if (reason instanceof ApiError && (reason.status===401 || reason.status===403)) needsAuth.value=true;
  } finally { busy.value=false; }
}
function search() {
  if (!keyword.value.trim()) return;
  void run(async () => {
    candidate.value=undefined; items.value=[]; searched.value=false; clearDetails();
    const found=await api<LookupResult>('/registry/tianyan/query',{data:{mode:'search',query:keyword.value.trim()}});
    items.value=found.items ?? [];
    searched.value=true;
  });
}
function choose(item:Candidate) { candidate.value=item; clearDetails(); }
function lookup(mode:Lookup,page=1) {
  const target=candidate.value;
  if (!target) return;
  void run(async () => {
    const data=await api<LookupResult>('/registry/tianyan/query',{data:{mode,query:target.credit_code || target.name,page}});
    result[mode]=data;
    pages[mode]=page;
    if (mode==='registration') chosen.value=registrationRows.value
      .filter(field => !props.entity?.[field.key]).map(field=>field.key);
  });
}
function authorize() {
  void run(async () => { authorization.value=await api('/registry/tianyan/authorize',{data:{}}); });
}
function finishAuthorization() {
  void run(async () => {
    await api('/registry/tianyan/resume',{data:{}});
    needsAuth.value=false;
    authorization.value=undefined;
  });
}
function useReference() {
  const when=result.registration?.queried_at;
  if (!anchorMatches.value || !when || !chosen.value.length) return;
  const values=Object.fromEntries(chosen.value.map(key=>[key,registration.value[key]])) as Partial<RegistryEntity>;
  emit('use',values,when);
  open.value=false;
}
function display(value:unknown) { return Array.isArray(value) ? value.join('、') : String(value ?? ''); }
function columns(rows:Record<string,string>[]) { return [...new Set(rows.flatMap(row=>Object.keys(row)))]; }
</script>

<template>
  <el-drawer v-model="open" title="天眼查资料" size="min(100%, 790px)" append-to-body :close-on-click-modal="false"
    :close-on-press-escape="!busy" :show-close="!busy">
    <div class="stack tianyan-panel" v-loading="busy">
      <el-alert v-if="installed===false" type="warning" show-icon :closable="false" title="本机尚未找到天眼 AI CLI">
        <a href="https://www.tianyancha.com/ai/guide.md" target="_blank" rel="noopener noreferrer">查看官方安装指南</a>
      </el-alert>
      <el-form class="tianyan-search" @submit.prevent="search">
        <el-input v-model="keyword" placeholder="公司全称、曾用名或统一社会信用代码" aria-label="天眼查企业名称或信用代码" :maxlength="200" clearable />
        <el-button type="primary" :icon="Search" native-type="submit" :disabled="!keyword.trim() || installed!==true || busy">查找企业</el-button>
      </el-form>
      <el-alert v-if="error" type="error" :title="error" :closable="false" show-icon />
      <div v-if="needsAuth || authorization" class="stack tianyan-authorization">
        <el-button v-if="!authorization" :disabled="busy" @click="authorize">发起天眼 AI 授权</el-button>
        <template v-else>
          <div class="actions"><el-link :href="authorization.url" target="_blank" rel="noopener noreferrer" type="primary">打开天眼查授权页</el-link>
            <span>验证码 <code>{{ authorization.code }}</code></span></div>
          <div><el-button :disabled="busy" @click="finishAuthorization">我已完成网页授权</el-button>
            <el-button :disabled="busy" @click="authorize">重新获取验证码</el-button></div>
        </template>
      </div>
      <el-empty v-if="searched && !items.length" description="未查到匹配企业" :image-size="64" />
      <div v-if="items.length && !candidate" class="stack" aria-label="企业候选">
        <h3>选择要核对的企业</h3>
        <article v-for="item in items" :key="item.credit_code || item.external_id || item.name" class="panel-title tianyan-candidate">
          <div><strong>{{ item.name }}</strong>
            <p class="muted">{{ [item.credit_code,item.status,item.legal_person].filter(Boolean).join(' · ') }}</p></div>
          <el-button size="small" :aria-label="'选择 '+item.name" @click="choose(item)">选择</el-button>
        </article>
      </div>
      <template v-if="candidate">
        <header class="panel-title tianyan-selected"><div><strong>{{ candidate.name }}</strong>
          <p class="muted">{{ candidate.credit_code || candidate.status }}</p></div>
          <div class="actions">
            <el-link v-if="companyUrl" :href="companyUrl" target="_blank" rel="noopener noreferrer" type="primary">打开天眼查官网</el-link>
            <el-button size="small" @click="candidate=undefined; clearDetails()">重新选择</el-button>
          </div>
        </header>
        <el-tabs v-model="tab">
          <el-tab-pane v-for="(caption,key) in captions" :key="key" :label="caption" :name="key">
            <div v-if="tab===key" class="stack">
              <div class="actions"><el-button :disabled="busy" type="primary" plain @click="lookup(key,pages[key])">查询{{ caption }}</el-button>
                <time v-if="result[key]" class="muted">查询时间 {{ stamp(result[key]!.queried_at) }}</time></div>
              <template v-if="key==='registration' && result.registration">
                <el-empty v-if="!registrationRows.length && !registration.legal_person" description="未返回可展示的登记信息" :image-size="62" />
                <div v-else class="stack">
                  <p v-if="registration.legal_person" class="tianyan-person">法定代表人 {{ registration.legal_person }}</p>
                  <el-checkbox-group v-model="chosen">
                    <div v-for="field in registrationRows" :key="field.key" class="tianyan-field">
                      <el-checkbox :value="field.key" :disabled="!anchorMatches">{{ field.label }}</el-checkbox>
                      <span>{{ display(registration[field.key]) }}</span>
                    </div>
                  </el-checkbox-group>
                  <el-alert v-if="!anchorMatches" title="查询企业与当前档案标识不同，请核对公司名称和信用代码。" type="info" :closable="false" />
                  <div><el-button :disabled="!anchorMatches || !chosen.length" type="primary" @click="useReference">带入所选登记字段</el-button></div>
                </div>
              </template>
              <template v-else-if="result[key]">
                <el-empty v-if="!result[key]?.tables?.length" description="此次查询未返回可展示的记录" :image-size="62" />
                <section v-for="table in result[key]?.tables" :key="table.source" class="stack tianyan-table">
                  <h3>{{ table.source }}</h3>
                  <el-table :data="table.rows" table-layout="auto" size="small">
                    <el-table-column v-for="column in columns(table.rows)" :key="column" :prop="column" :label="column" min-width="102" />
                  </el-table>
                </section>
                <div v-if="pages[key]>1 || result[key]?.has_more" class="actions">
                  <el-button size="small" :disabled="pages[key]<=1 || busy" @click="lookup(key,pages[key]-1)">上一页</el-button>
                  <el-button size="small" :disabled="!result[key]?.has_more || busy" @click="lookup(key,pages[key]+1)">下一页</el-button>
                </div>
              </template>
            </div>
          </el-tab-pane>
        </el-tabs>
      </template>
    </div>
  </el-drawer>
</template>

<style scoped>
.tianyan-search { display:flex; align-items:center; gap:8px; }
.tianyan-search .el-button, .tianyan-candidate .el-button, .tianyan-selected .el-button { flex:none; }
.tianyan-candidate, .tianyan-selected { padding:9px 0; border-bottom:1px solid var(--stroke); overflow-wrap:anywhere; }
.tianyan-panel h3, .tianyan-panel p { margin:0; }
.tianyan-panel h3 { font-size:1rem; }
.tianyan-candidate .muted, .tianyan-selected .muted { margin-top:4px; }
.tianyan-field { display:grid; grid-template-columns:minmax(105px,28%) minmax(0,1fr); align-items:baseline;
  gap:8px; padding:4px 0; border-bottom:1px solid var(--stroke); font-size:.9rem; line-height:1.5; overflow-wrap:anywhere; }
.tianyan-field :deep(.el-checkbox__label) { white-space:normal; }
.tianyan-table { min-width:0; }
.tianyan-authorization { align-items:flex-start; }
@media(max-width:420px) { .tianyan-search { align-items:stretch; flex-direction:column; } }
</style>
