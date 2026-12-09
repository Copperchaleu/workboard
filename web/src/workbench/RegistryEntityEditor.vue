<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { Delete, Plus } from '@element-plus/icons-vue';
import { ElMessage } from 'element-plus';
import { api, fail, newKey } from './client';
import RegistryChangeFields from './RegistryChangeFields.vue';
import TextField from './TextField.vue';
import { companyFields, emptyChange, entityPath, registryPath, type CompanyField, type EntityKind, type RegistryEntity } from './registry';

const open = defineModel<boolean>({required:true});
const props = defineProps<{ entity?:RegistryEntity; kind:EntityKind; seed?:Partial<RegistryEntity>; source?:string;
  sourceNote?:string; archive?:boolean; evidence?:{id:number;label:string}[] }>();
const emit = defineEmits<{saved:[item:RegistryEntity]}>();
const change = ref(emptyChange());
const name = ref('');
const aliases = ref<string[]>([]);
const managed = ref(true);
const archived = ref(false);
const note = ref('');
const details = ref({} as Record<CompanyField,string>);
const custom = ref<{key:string;value:string}[]>([]);
const saving = ref(false);
const nameLabel = computed(() => props.kind === 'person' ? '姓名' : '公司名称');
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
  details.value = Object.fromEntries(companyFields.map(field => [field.key,entity[field.key] ?? ''])) as Record<CompanyField,string>;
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
    ...(props.kind === 'company' ? Object.fromEntries(companyFields.map(field => {
      const value = (details.value[field.key] || '').trim();
      return [field.key,'date' in field ? value || null : value];
    })) : {}),
  };
}

async function save() {
  if (!name.value.trim() || saving.value) return;
  saving.value = true;
  try {
    const entity = props.entity;
    const values = fields();
    let result:RegistryEntity;
    if (entity) {
      const patch = Object.fromEntries(Object.entries(values).filter(([key,value]) => {
        const previous = entity[key as keyof RegistryEntity];
        const fallback = key === 'aliases' ? [] : key === 'custom_fields' ? {} : typeof value === 'boolean' ? false : value === null ? null : '';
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
  <el-dialog v-model="open" :title="title" width="min(94vw,720px)" :close-on-click-modal="false"
    :close-on-press-escape="!saving" :show-close="!saving">
    <el-form label-position="top" class="form-grid" :disabled="saving" @submit.prevent="save">
      <template v-if="archive === undefined">
        <el-form-item :label="nameLabel" required class="span-all"><TextField v-model="name" :label="nameLabel" :maxlength="200" /></el-form-item>
        <el-form-item v-if="kind==='company'" label="主体范围"><el-segmented v-model="managed" aria-label="主体范围"
          :options="[{label:'管理主体',value:true},{label:'关联公司',value:false}]" /></el-form-item>
        <el-form-item :label="kind==='company' ? '曾用名' : '别名'" :class="{'span-all':kind==='person'}">
          <el-select v-model="aliases" multiple filterable allow-create default-first-option clearable
            :multiple-limit="50" aria-label="曾用名或别名" placeholder="输入后按回车" class="field-control">
            <el-option v-for="alias in aliases" :key="alias" :label="alias" :value="alias" />
          </el-select>
        </el-form-item>
        <template v-if="kind==='company'">
          <el-form-item v-for="field in companyFields" :key="field.key" :label="field.label" :class="{'span-all':'wide' in field}">
            <el-date-picker v-if="'date' in field" v-model="details[field.key]" value-format="YYYY-MM-DD"
              :aria-label="field.label" class="field-control" />
            <el-input v-else-if="field.key==='business_scope'" v-model="details[field.key]" type="textarea" :rows="3"
              :aria-label="field.label" :maxlength="field.max" />
            <TextField v-else v-model="details[field.key]" :label="field.label" :maxlength="field.max" />
          </el-form-item>
        </template>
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
.registry-custom-row { display:grid; grid-template-columns:minmax(0,1fr) minmax(0,1.5fr) auto; gap:8px; margin-top:7px; }
.registry-custom h3 { font-size:1rem; margin:0; }
.registry-entity-name { margin:0; overflow-wrap:anywhere; font-weight:650; }
</style>
