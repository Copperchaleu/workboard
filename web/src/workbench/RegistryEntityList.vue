<script setup lang="ts">
import { computed } from 'vue';
import { Plus, Search } from '@element-plus/icons-vue';
import { entityLabel, registryHref, registryTabs, type EntityKind, type RegistryEntity,
  type RegistryListFilters, type RegistryView } from './registry';

const props=defineProps<{kind:EntityKind; data:RegistryView}>();
const emit=defineEmits<{create:[]; reference:[]}>();
const filters=defineModel<RegistryListFilters>({required:true});
const company=computed(()=>props.kind==='company');
const tab=computed(()=>company.value ? 'companies' : 'people');
const categories=[{label:'全部公司',value:'all'},{label:'管理公司',value:'managed'},{label:'关联公司',value:'related'}];
const pageSize=20;
type Appointment = {company:RegistryEntity; roles:Set<string>};

function updateFilters(patch:Partial<RegistryListFilters>) {
  filters.value={...filters.value,...patch,page:1};
}
const query=computed({get:()=>filters.value.query,set:query=>updateFilters({query})});
const category=computed({get:()=>filters.value.category,set:category=>updateFilters({category})});
const includeArchived=computed({get:()=>filters.value.includeArchived,set:includeArchived=>updateFilters({includeArchived})});
const matching=computed(()=>{
  const search=filters.value.query.trim().normalize('NFC').toLocaleLowerCase('zh-CN');
  return props.data.entities.filter(entity=>entity.kind===props.kind
    && (filters.value.includeArchived || !entity.archived)
    && (!company.value || category.value==='all' || Boolean(entity.managed)===(category.value==='managed'))
    && (!search || [entity.name,...(entity.aliases ?? []),entity.credit_code,entity.taxpayer_id,entity.enterprise_level]
      .some(text=>text?.normalize('NFC').toLocaleLowerCase('zh-CN').includes(search))))
    .sort((left,right)=>left.name.localeCompare(right.name,'zh-CN') || left.id-right.id);
});
const currentPage=computed({
  get:()=>Math.min(filters.value.page,Math.max(1,Math.ceil(matching.value.length/pageSize))),
  set:page=>{ filters.value={...filters.value,page}; },
});

const appointments=computed(()=>{
  const entities=new Map(props.data.entities.map(entity=>[entity.id,entity]));
  const representatives=new Map<number,Set<string>>();
  const offices=new Map<number,Map<number,Appointment>>();
  for (const relation of props.data.relations) {
    if (!relation.active || (relation.type!=='legal_representative' && relation.type!=='position')) continue;
    const person=entities.get(relation.from_id);
    const employer=entities.get(relation.to_id);
    if (person?.kind!=='person' || employer?.kind!=='company') continue;
    if (relation.type==='legal_representative' && !person.archived) {
      const names=representatives.get(employer.id) ?? new Set<string>();
      names.add(person.name);
      representatives.set(employer.id,names);
    }
    if (employer.archived) continue;
    const personOffices=offices.get(person.id) ?? new Map<number,Appointment>();
    const office=personOffices.get(employer.id) ?? {company:employer,roles:new Set<string>()};
    office.roles.add(relation.type==='legal_representative' ? '法定代表人' : relation.label || '任职');
    personOffices.set(employer.id,office);
    offices.set(person.id,personOffices);
  }
  return {representatives,offices};
});
const rows=computed(()=>{
  const start=(currentPage.value-1)*pageSize;
  const {representatives,offices}=appointments.value;
  return matching.value.slice(start,start+pageSize).map((entity,index)=>({
    entity,sequence:start+index+1,
    representatives:[...(representatives.get(entity.id) ?? [])].join('、'),
    offices:[...(offices.get(entity.id)?.values() ?? [])]
      .sort((left,right)=>left.company.name.localeCompare(right.company.name,'zh-CN'))
      .map(office=>({company:office.company,roles:[...office.roles].join('、')})),
  }));
});
const emptyText=computed(()=>company.value ? '暂无符合条件的公司' : '暂无符合条件的人员');

function profileHref(id:number) { return registryHref(id,undefined,{tab:tab.value}); }
function graphHref(id:number) { return registryHref(undefined,undefined,{tab:'graph',focusId:id}); }
</script>

<template>
  <section class="panel list-panel" :class="{'registry-company-list':company}" :aria-label="registryTabs[tab]">
    <div class="list-controls registry-list-controls">
      <el-input v-model="query" :prefix-icon="Search" clearable class="field-control"
        :placeholder="company ? '搜索公司名称、曾用名、税号或信用代码' : '搜索姓名或别名'" :aria-label="company ? '搜索公司' : '搜索人员'" />
      <el-segmented v-if="company" v-model="category" :options="categories" aria-label="公司类别" />
      <el-checkbox v-model="includeArchived">含已停用</el-checkbox>
      <div class="actions registry-list-actions">
        <el-button v-if="company" :icon="Search" @click="emit('reference')">天眼查资料</el-button>
        <el-button type="primary" :icon="Plus" @click="emit('create')">{{ company ? '新增公司' : '新增人员' }}</el-button>
      </div>
    </div>
    <div class="desktop-ledger table-wrap">
      <el-table :data="rows" :row-key="row=>String(row.entity.id)" :empty-text="emptyText">
        <el-table-column v-if="company" label="序号" prop="sequence" width="53" align="center" />
        <el-table-column :label="company ? '公司名称' : '姓名'" min-width="170">
          <template #default="{row}">
            <div class="registry-entity-name">
              <a class="table-title" :href="profileHref(row.entity.id)">{{ row.entity.name }}</a>
              <el-tag v-if="row.entity.archived" size="small" type="info" disable-transitions>已停用</el-tag>
            </div>
          </template>
        </el-table-column>
        <template v-if="company">
          <el-table-column label="类别" min-width="82">
            <template #default="{row}">{{ entityLabel(row.entity) }}</template>
          </el-table-column>
          <el-table-column label="企业级次" min-width="84">
            <template #default="{row}">{{ row.entity.enterprise_level || '—' }}</template>
          </el-table-column>
          <el-table-column label="纳税人识别编号" min-width="155">
            <template #default="{row}"><span class="numeric wrap-text">{{ row.entity.taxpayer_id || '—' }}</span></template>
          </el-table-column>
          <el-table-column label="统一社会信用代码" min-width="158">
            <template #default="{row}"><span class="numeric">{{ row.entity.credit_code || '—' }}</span></template>
          </el-table-column>
          <el-table-column label="法定代表人" min-width="110">
            <template #default="{row}">{{ row.representatives || '—' }}</template>
          </el-table-column>
          <el-table-column label="登记状态" min-width="90">
            <template #default="{row}">{{ row.entity.status || '—' }}</template>
          </el-table-column>
        </template>
        <el-table-column v-else label="任职公司与职务" min-width="270">
          <template #default="{row}">
            <ul v-if="row.offices.length" class="registry-offices">
              <li v-for="office in row.offices" :key="office.company.id">
                <a :href="profileHref(office.company.id)">{{ office.company.name }}</a><span class="muted">{{ office.roles }}</span>
              </li>
            </ul>
            <span v-else class="muted">—</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="102" align="right">
          <template #default="{row}">
            <a v-if="!row.entity.archived" class="action-link" :href="graphHref(row.entity.id)" :aria-label="`查看${row.entity.name}的图谱`">查看图谱</a>
          </template>
        </el-table-column>
      </el-table>
    </div>
    <div class="mobile-ledger">
      <ul v-if="rows.length" class="mobile-projects registry-mobile-list">
        <li v-for="row in rows" :key="row.entity.id">
          <div class="registry-mobile-heading">
            <div class="registry-entity-name">
              <span v-if="company" class="muted numeric" :aria-label="'序号 '+row.sequence">{{ row.sequence }}</span>
              <a class="table-title" :href="profileHref(row.entity.id)">{{ row.entity.name }}</a>
              <el-tag v-if="row.entity.archived" size="small" type="info" disable-transitions>已停用</el-tag>
            </div>
            <a v-if="!row.entity.archived" class="action-link" :href="graphHref(row.entity.id)" :aria-label="`查看${row.entity.name}的图谱`">查看图谱</a>
          </div>
          <template v-if="company">
            <p class="muted">{{ [entityLabel(row.entity),row.entity.enterprise_level,row.entity.status].filter(Boolean).join(' · ') }}</p>
            <p v-if="row.entity.taxpayer_id" class="muted numeric">纳税人识别编号 {{ row.entity.taxpayer_id }}</p>
            <p v-if="row.entity.credit_code" class="muted numeric">统一社会信用代码 {{ row.entity.credit_code }}</p>
            <p v-if="row.representatives" class="muted">法定代表人 {{ row.representatives }}</p>
          </template>
          <ul v-else-if="row.offices.length" class="registry-offices">
            <li v-for="office in row.offices" :key="office.company.id">
              <a :href="profileHref(office.company.id)">{{ office.company.name }}</a><span class="muted">{{ office.roles }}</span>
            </li>
          </ul>
        </li>
      </ul>
      <el-empty v-else :image-size="62" :description="emptyText" />
    </div>
    <div class="list-footer">
      <span class="muted">共 {{ matching.length }} {{ company ? '家公司' : '人' }}</span>
      <el-pagination v-if="matching.length>pageSize" v-model:current-page="currentPage" :page-size="pageSize" :total="matching.length"
        layout="prev, pager, next" :pager-count="5" background small />
    </div>
  </section>
</template>

<style scoped>
.registry-list-controls .el-checkbox { margin-right:0; }
.registry-list-actions { margin-inline-start:auto; }
.registry-entity-name { display:flex; align-items:baseline; flex-wrap:wrap; gap:4px 8px; min-width:0; }
.registry-entity-name a { overflow-wrap:anywhere; }
.registry-offices { display:grid; gap:3px; padding:0; list-style:none; }
.registry-offices li { display:flex; flex-wrap:wrap; align-items:baseline; gap:2px 9px; overflow-wrap:anywhere; }
.registry-mobile-heading { display:flex; align-items:baseline; justify-content:space-between; gap:9px; }
.registry-mobile-heading > .action-link { flex:none; font-size:13px; }
.registry-mobile-list .registry-offices { margin-top:4px; }
@media(max-width:1100px) {
  .registry-company-list .desktop-ledger { display:none; }
  .registry-company-list .mobile-ledger { display:block; padding:0 12px; }
}
</style>
