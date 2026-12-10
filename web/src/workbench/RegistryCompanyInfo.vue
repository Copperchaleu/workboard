<script setup lang="ts">
import { computed, ref } from 'vue';
import { companyFieldLabels, companyFieldsFor, companyInfoGroups, companyOfficerRoles, companyShareholdings,
  directShareholdingRatio, registryHref, type CompanyInfoGroup, type CompanyOfficerRole, type RegistryEntity,
  type RegistryLocation, type RegistryRelation } from './registry';

const props=defineProps<{company:RegistryEntity; entities:Map<number,RegistryEntity>; relations:RegistryRelation[]; location:RegistryLocation}>();
const group=ref<CompanyInfoGroup>('basic');
const shareholders=computed(()=>companyShareholdings(props.company.id,props.entities,props.relations));
const upperShareholder=computed(()=>props.company.upper_shareholder_id ? props.entities.get(props.company.upper_shareholder_id) : undefined);
const upperRatio=computed(()=>directShareholdingRatio(shareholders.value,props.company.upper_shareholder_id));
const workerRoles: Record<string,CompanyOfficerRole> = {
  职工董事:'职工代表董事',其中职工代表董事:'职工代表董事',职工监事:'职工代表监事',其中职工代表监事:'职工代表监事',
};
const officers=computed(()=>{
  const roster=new Map<CompanyOfficerRole,Map<number,RegistryEntity>>();
  for (const relation of props.relations) {
    if (!relation.active || relation.to_id!==props.company.id || (relation.type!=='position' && relation.type!=='legal_representative')) continue;
    const person=props.entities.get(relation.from_id);
    if (!person || person.kind!=='person' || person.archived) continue;
    const roles=relation.type==='legal_representative' ? ['法定代表人'] : (relation.label ?? '').split(/[、，,；;/]/).map(role=>role.trim());
    for (const label of roles) {
      const role=workerRoles[label] ?? label;
      if (!Object.hasOwn(companyOfficerRoles,role)) continue;
      const positions=[role as CompanyOfficerRole];
      if (role==='职工代表董事') positions.push('董事');
      if (role==='职工代表监事') positions.push('监事');
      for (const position of positions) {
        const members=roster.get(position) ?? new Map<number,RegistryEntity>();
        members.set(person.id,person);
        roster.set(position,members);
      }
    }
  }
  return roster;
});

function yesNo(value?:boolean|null) { return value==null ? '—' : value ? '是' : '否'; }
function percentage(value?:string|null) { return value ? value+'%' : '—'; }
function profileHref(id:number) { return registryHref(id,undefined,props.location); }
</script>

<template>
  <section aria-label="公司档案信息">
    <el-tabs v-model="group" class="company-info-tabs">
      <el-tab-pane v-for="(label,key) in companyInfoGroups" :key="key" :name="key" :label="label" lazy>
        <div class="stack">
          <dl class="company-info-fields">
            <template v-if="key==='basic'">
              <div><dt>公司名称</dt><dd>{{ company.name }}</dd></div>
              <div><dt>曾用名</dt><dd>{{ company.aliases?.join('、') || '—' }}</dd></div>
            </template>
            <template v-if="key==='equity'">
              <div><dt>{{ companyFieldLabels.upper_shareholder_id }}</dt><dd>
                <a v-if="upperShareholder" :href="profileHref(upperShareholder.id)">{{ upperShareholder.name }}</a>
                <span v-else>—</span>
              </dd></div>
              <div><dt>{{ companyFieldLabels.direct_shareholding_ratio }}</dt><dd class="numeric">{{ percentage(upperRatio) }}</dd></div>
            </template>
            <template v-for="field in companyFieldsFor(key)" :key="field.key">
              <div v-if="field.key!=='registered_capital' || company.registered_capital" :class="{'company-info-wide':field.wide}">
                <dt>{{ field.label }}</dt><dd :class="{numeric:field.input==='amount' || field.input==='percent'}">
                  {{ field.input==='percent' ? percentage(company[field.key]) : company[field.key] || '—' }}
                </dd>
              </div>
              <div v-if="field.key==='paid_in_capital_wan'"><dt>{{ companyFieldLabels.unpaid_capital_wan }}</dt>
                <dd class="numeric">{{ company.unpaid_capital_wan || '—' }}</dd></div>
            </template>
            <template v-if="key==='basic'">
              <div><dt>{{ companyFieldLabels.has_actual_business }}</dt><dd>{{ yesNo(company.has_actual_business) }}</dd></div>
              <div v-for="(text,name) in company.custom_fields" :key="name"><dt>{{ name }}</dt><dd>{{ text || '—' }}</dd></div>
              <div v-if="company.note" class="company-info-wide"><dt>备注</dt><dd>{{ company.note }}</dd></div>
            </template>
            <div v-if="key==='equity'"><dt>{{ companyFieldLabels.is_largest_shareholder }}</dt><dd>{{ yesNo(company.is_largest_shareholder) }}</dd></div>
            <template v-if="key==='officers'">
              <div v-for="(title,role) in companyOfficerRoles" :key="role">
                <dt>{{ title }}</dt><dd>
                  <ul v-if="officers.has(role)" class="officer-names">
                    <li v-for="person in officers.get(role)?.values()" :key="person.id"><a :href="profileHref(person.id)">{{ person.name }}</a></li>
                  </ul>
                  <span v-else>—</span>
                </dd>
              </div>
            </template>
          </dl>
          <section v-if="key==='equity'" class="stack" :aria-label="companyFieldLabels.shareholders">
            <header class="panel-title">
              <h2>{{ companyFieldLabels.shareholders }}</h2>
              <el-button tag="a" size="small" :href="registryHref(company.id,'relations',location)">查看工商关系</el-button>
            </header>
            <el-table :data="shareholders" :row-key="row=>String(row.relation.id)" size="small" empty-text="暂无已登记的有效股东">
              <el-table-column label="股东名称" min-width="140"><template #default="{row}">
                <a :href="profileHref(row.shareholder.id)">{{ row.shareholder.name }}</a>
              </template></el-table-column>
              <el-table-column label="持股比例" width="108" align="right"><template #default="{row}">
                <span class="numeric">{{ percentage(row.relation.ratio) }}</span>
              </template></el-table-column>
            </el-table>
          </section>
          <div v-if="key==='officers'" class="actions">
            <el-button tag="a" size="small" :href="registryHref(company.id,'relations',location)">查看工商关系</el-button>
          </div>
        </div>
      </el-tab-pane>
    </el-tabs>
  </section>
</template>

<style scoped>
.company-info-tabs :deep(.el-tabs__nav-wrap::after) { height:1px; }
.company-info-tabs :deep(.el-tabs__item) { padding-inline:13px; }
.company-info-fields { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:0 18px; margin:0; }
.company-info-fields > div { display:grid; grid-template-columns:minmax(112px,39%) minmax(0,1fr); gap:8px 12px;
  padding:9px 0; border-bottom:1px solid var(--stroke); }
.company-info-fields .company-info-wide { grid-column:1/-1; grid-template-columns:minmax(112px,19%) minmax(0,1fr); }
.company-info-fields dt { color:var(--subtle); font-weight:650; overflow-wrap:anywhere; }
.company-info-fields dd { overflow-wrap:anywhere; white-space:pre-wrap; }
.officer-names { display:flex; gap:2px 10px; flex-wrap:wrap; list-style:none; padding:0; }
@media(max-width:670px) {
  .company-info-fields { grid-template-columns:minmax(0,1fr); }
  .company-info-fields .company-info-wide { grid-template-columns:minmax(112px,39%) minmax(0,1fr); }
  .company-info-tabs :deep(.el-tabs__item) { padding-inline:8px; }
}
</style>
