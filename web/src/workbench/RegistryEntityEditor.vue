<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { Delete, Plus } from '@element-plus/icons-vue';
import { ElMessage } from 'element-plus';
import { api, fail, newKey } from './client';
import RegistryChangeFields from './RegistryChangeFields.vue';
import TextField from './TextField.vue';
import { companyFieldLabels, companyFields, companyFieldsFor, companyInfoGroups, companyShareholdings, directShareholdingRatio,
  emptyChange, entityPath, registryPath, type CompanyField, type CompanyInfoGroup, type EntityKind, type RegistryEntity, type RegistryRelation } from './registry';

const open = defineModel<boolean>({required:true});
const props = defineProps<{ entity?:RegistryEntity; kind:EntityKind; seed?:Partial<RegistryEntity>; source?:string;
  sourceNote?:string; archive?:boolean; evidence?:{id:number;label:string}[]; entities:Map<number,RegistryEntity>; relations:RegistryRelation[] }>();
const emit = defineEmits<{saved:[item:RegistryEntity]}>();
const change = ref(emptyChange());
const name = ref('');
const aliases = ref<string[]>([]);
const managed = ref(true);
const archived = ref(false);
const note = ref('');
const group = ref<`edit-${CompanyInfoGroup}`>('edit-basic');
const details = ref({} as Record<CompanyField,string>);
const upperShareholder = ref<number|null>(null);
const largestShareholder = ref<boolean|null>(null);
const hasActualBusiness = ref<boolean|null>(null);
const custom = ref<{key:string;value:string}[]>([]);
const saving = ref(false);
const nameLabel = computed(() => props.kind === 'person' ? '姓名' : '公司名称');
const companies = computed(() => [...props.entities.values()].filter(entity=>entity.kind==='company' && !entity.archived));
const shareholdings = computed(() => companyShareholdings(props.entity?.id,props.entities,props.relations));
const upperChoices = computed(() => {
  const choices=new Map(shareholdings.value.filter(item=>item.shareholder.kind==='company')
    .map(({shareholder})=>[shareholder.id,{id:shareholder.id,name:shareholder.name,active:true}]));
  const previous=props.entity?.upper_shareholder_id;
  const shareholder=previous ? props.entities.get(previous) : undefined;
  if (shareholder && !choices.has(shareholder.id)) {
    choices.set(shareholder.id,{id:shareholder.id,name:shareholder.name+' · 当前无有效持股',active:false});
  }
  return [...choices.values()];
});
const upperRatio = computed(() => directShareholdingRatio(shareholdings.value,upperShareholder.value));
const title = computed(() => {
  if (props.archive !== undefined) return props.archive ? '停用档案' : '恢复档案';
  return (props.entity ? '编辑' : '新增') + (props.kind === 'person' ? '人员' : '公司');
});
let requestId = '';

watch(open, visible => {
  if (!visible) return;
  const entity = {...props.entity,...props.seed};
  name.value = entity.name ?? '';
  aliases.value = [...(entity.aliases ?? [])];
  managed.value = props.kind === 'company' && (entity.managed ?? true);
  archived.value = props.archive ?? entity.archived ?? false;
  note.value = entity.note ?? '';
  group.value = 'edit-basic';
  details.value = Object.fromEntries(companyFields.map(field => [field.key,entity[field.key] ?? ''])) as Record<CompanyField,string>;
  upperShareholder.value = entity.upper_shareholder_id ?? null;
  largestShareholder.value = entity.is_largest_shareholder ?? null;
  hasActualBusiness.value = entity.has_actual_business ?? null;
  custom.value = Object.entries(entity.custom_fields ?? {}).map(([key,value]) => ({key,value}));
  change.value = {...emptyChange(),source:props.source ?? '',note:props.sourceNote ?? ''};
  requestId = newKey();
}, {immediate:true});

function fields() {
  const extra = custom.value.filter(row => row.key.trim()).map(row => [row.key.trim(),row.value.trim()]);
  if (extra.length !== new Set(extra.map(([key]) => key)).size) throw new Error('自定义信息名称不能重复。');
  if (custom.value.some(row => row.value.trim() && !row.key.trim())) throw new Error('请填写自定义信息名称。');
  return {
    name:name.value.trim(), aliases:aliases.value, managed:managed.value, archived:archived.value,
    note:note.value.trim(), custom_fields:Object.fromEntries(extra),
    ...(props.kind === 'company' ? {
      ...Object.fromEntries(companyFields.map(field => {
        const value = (details.value[field.key] || '').trim();
        return [field.key,'input' in field && field.input==='date' ? value || null : value];
      })),
      upper_shareholder_id:typeof upperShareholder.value==='number' ? upperShareholder.value : null,
      is_largest_shareholder:typeof largestShareholder.value==='boolean' ? largestShareholder.value : null,
      has_actual_business:typeof hasActualBusiness.value==='boolean' ? hasActualBusiness.value : null,
    } : {}),
  };
}

async function save() {
  if (!name.value.trim() || saving.value) return;
  saving.value = true;
  try {
    const entity = props.entity;
    const values = props.archive===undefined ? fields() : {archived:archived.value};
    let result:RegistryEntity;
    if (entity) {
      const patch = Object.fromEntries(Object.entries(values).filter(([key,value]) => {
        const previous = entity[key as keyof RegistryEntity];
        const optional=key==='upper_shareholder_id' || key==='is_largest_shareholder' || key==='has_actual_business';
        const fallback = key==='aliases' ? [] : key==='custom_fields' ? {} : optional || value===null ? null : typeof value==='boolean' ? false : '';
        return JSON.stringify(value) !== JSON.stringify(previous ?? fallback);
      }));
      result = await api<RegistryEntity>(entityPath(entity.id),{method:'PATCH',data:{fields:patch,change:change.value}});
    } else {
      result = await api<RegistryEntity>(registryPath+'/entities',{data:{
        kind:props.kind,request_id:requestId,fields:values,change:change.value,
      }});
    }
    open.value = false;
    emit('saved',result);
    ElMessage.success('已保存工商档案');
  } catch (reason) { fail(reason); }
  finally { saving.value = false; }
}
</script>

<template>
  <el-dialog v-model="open" :title="title" width="min(94vw,760px)" top="5vh" :close-on-click-modal="false"
    :close-on-press-escape="!saving" :show-close="!saving">
    <el-form label-position="top" class="form-grid registry-entity-form" :disabled="saving" @submit.prevent="save">
      <template v-if="archive === undefined">
        <el-form-item :label="nameLabel" required class="span-all"><TextField v-model="name" :label="nameLabel" :maxlength="200" /></el-form-item>
        <el-form-item v-if="kind==='company'" label="公司范围"><el-segmented v-model="managed" aria-label="公司范围"
          :options="[{label:'管理公司',value:true},{label:'关联公司',value:false}]" /></el-form-item>
        <el-form-item :label="kind==='company' ? '曾用名' : '别名'" :class="{'span-all':kind==='person'}">
          <el-select v-model="aliases" multiple filterable allow-create default-first-option clearable
            :multiple-limit="50" aria-label="曾用名或别名" placeholder="输入后按回车" class="field-control">
            <el-option v-for="alias in aliases" :key="alias" :label="alias" :value="alias" />
          </el-select>
        </el-form-item>
        <el-tabs v-if="kind==='company'" v-model="group" class="span-all registry-entity-tabs">
          <el-tab-pane v-for="(label,key) in companyInfoGroups" :key="key" :name="`edit-${key}`" :label="label" lazy>
            <div class="form-grid">
              <el-form-item v-if="key==='equity'" :label="companyFieldLabels.upper_shareholder_id">
                <el-select v-if="upperChoices.length" v-model="upperShareholder" filterable clearable class="field-control"
                  :aria-label="companyFieldLabels.upper_shareholder_id" placeholder="选择本表采用的上级持股单位">
                  <el-option v-for="item in upperChoices" :key="item.id" :label="item.name" :value="item.id"
                    :disabled="!item.active && item.id!==upperShareholder" />
                </el-select>
                <span v-else class="muted">登记股权关系后可选择上级单位</span>
              </el-form-item>
              <el-form-item v-if="key==='equity'" :label="companyFieldLabels.direct_shareholding_ratio">
                <span class="numeric">{{ upperRatio ? upperRatio+'%' : '—' }}</span>
              </el-form-item>
              <el-form-item v-for="field in companyFieldsFor(key)" :key="field.key" :label="field.label" :class="{'span-all':field.wide}">
                <el-date-picker v-if="field.input==='date'" v-model="details[field.key]" value-format="YYYY-MM-DD"
                  :aria-label="field.label" class="field-control" />
                <el-input v-else-if="field.input==='textarea'" v-model="details[field.key]" type="textarea" :rows="field.key==='business_scope' ? 3 : 2"
                  :aria-label="field.label" :maxlength="field.max" :placeholder="field.placeholder" />
                <el-input v-else-if="field.input==='amount' || field.input==='percent'" v-model="details[field.key]" inputmode="decimal" clearable
                  :aria-label="field.label" :maxlength="field.max" :placeholder="field.placeholder">
                  <template v-if="field.input==='percent'" #suffix>%</template>
                </el-input>
                <TextField v-else v-model="details[field.key]" :label="field.label" :maxlength="field.max" :placeholder="field.placeholder"
                  :choices="field.suggest ? companies.map(entity=>entity[field.key]) : undefined" />
              </el-form-item>
              <el-form-item v-if="key==='basic'" :label="companyFieldLabels.has_actual_business">
                <el-select v-model="hasActualBusiness" clearable placeholder="可留空" :aria-label="companyFieldLabels.has_actual_business" class="field-control">
                  <el-option label="是" :value="true"/><el-option label="否" :value="false"/>
                </el-select>
              </el-form-item>
              <el-form-item v-if="key==='equity'" :label="companyFieldLabels.is_largest_shareholder">
                <el-select v-model="largestShareholder" clearable placeholder="可留空" :aria-label="companyFieldLabels.is_largest_shareholder" class="field-control">
                  <el-option label="是" :value="true"/><el-option label="否" :value="false"/>
                </el-select>
              </el-form-item>
              <p v-if="key==='officers'" class="muted span-all">人员名单依据工商关系中的任职记录显示。</p>
            </div>
          </el-tab-pane>
        </el-tabs>
        <el-form-item label="档案备注" class="span-all"><el-input v-model="note" aria-label="档案备注" :maxlength="4000" type="textarea" :rows="2" /></el-form-item>
        <section class="span-all registry-custom">
          <header class="panel-title"><h3>自定义信息</h3><el-button :icon="Plus" size="small" :disabled="saving || custom.length>=50"
            @click="custom.push({key:'',value:''})">添加字段</el-button></header>
          <div v-for="(field,index) in custom" :key="index" class="registry-custom-row">
            <TextField v-model="field.key" label="字段名称" placeholder="字段名称" :maxlength="80" :disabled="saving" />
            <TextField v-model="field.value" label="字段内容" placeholder="字段内容" :maxlength="1000" :disabled="saving" />
            <el-button :icon="Delete" :aria-label="'移除字段 '+(index+1)" :disabled="saving" @click="custom.splice(index,1)" />
          </div>
        </section>
      </template>
      <p v-else class="span-all registry-entity-name">{{ name }}</p>
      <RegistryChangeFields v-model="change" :evidence="evidence" />
    </el-form>
    <template #footer>
      <el-button :disabled="saving" @click="open=false">取消</el-button>
      <el-button :type="archive ? 'danger' : 'primary'" :disabled="!name.trim()" :loading="saving" @click="save">
        {{ archive === undefined ? '保存档案' : archive ? '确认停用' : '恢复档案' }}
      </el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.registry-entity-form { max-height:calc(90dvh - 112px); overflow-y:auto; padding-inline:3px; }
.registry-entity-tabs :deep(.el-tabs__item) { padding-inline:12px; }
.registry-custom-row { display:grid; grid-template-columns:minmax(0,1fr) minmax(0,1.5fr) auto; gap:8px; margin-top:7px; }
.registry-custom h3 { font-size:1rem; margin:0; }
.registry-entity-name { margin:0; overflow-wrap:anywhere; font-weight:650; }
</style>
