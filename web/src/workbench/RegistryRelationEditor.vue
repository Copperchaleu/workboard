<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue';
import { ElMessage } from 'element-plus';
import { api, fail, newKey, projects } from './client';
import RegistryChangeFields from './RegistryChangeFields.vue';
import TextField from './TextField.vue';
import { emptyChange, entityLabel, relationPath, relations, type RegistryEntity, type RegistryRelation, type RelationType } from './registry';
import { projectOptionLabel } from './types';

const open = defineModel<boolean>({required:true});
const props = defineProps<{ relation?:RegistryRelation; initialEntity?:RegistryEntity; initialType?:RelationType;
  entities:RegistryEntity[]; archive?:boolean; evidenceByEntity:Map<number,{id:number;label:string}[]> }>();
const emit = defineEmits<{saved:[item:RegistryRelation]; participants:[ids:number[]]}>();
const fields = reactive({
  type:'shareholding' as RelationType, from_id:undefined as number | undefined, to_id:undefined as number | undefined,
  label:'', ratio:'', subscribed:'', paid:'', starts_on:null as string | null, ends_on:null as string | null,
  project_id:null as number | null, note:'', archived:false,
});
const change = ref(emptyChange());
const saving = ref(false);
const definition = computed(() => relations[fields.type]);
const valid = computed(() => fields.from_id && fields.to_id && fields.from_id !== fields.to_id
  && (!['position','other'].includes(fields.type) || fields.label.trim()));
const fromChoices = computed(() => props.entities.filter(item => {
  if (item.archived && item.id !== fields.from_id) return false;
  if (definition.value.group === 'people') return item.kind === 'person';
  return fields.type === 'shareholding' || item.kind === 'company';
}));
const toChoices = computed(() => props.entities.filter(item =>
  item.kind === 'company' && (!item.archived || item.id === fields.to_id)));
const evidence = computed(() => {
  const reached = [fields.from_id,fields.to_id,props.relation?.from_id,props.relation?.to_id];
  return [...new Set(reached)].flatMap(id => id === undefined ? [] : props.evidenceByEntity.get(id) ?? []);
});
const linkedProjects = computed(() => projects.value.filter(project => {
  if (project.id === fields.project_id || !project.subject) return true;
  const matches = props.entities.filter(entity => [entity.name,...(entity.aliases ?? [])].includes(project.subject));
  return !matches.length || matches.some(entity => entity.id === fields.from_id || entity.id === fields.to_id);
}));
let requestId = '';

watch(open, visible => {
  if (!visible) return;
  const current = props.relation;
  const anchor = props.initialEntity;
  Object.assign(fields,{type:current?.type ?? props.initialType ?? (anchor?.kind==='person' ? 'position' : 'shareholding'),
    from_id:current?.from_id ?? (anchor?.kind==='person' ? anchor.id : undefined),
    to_id:current?.to_id ?? (anchor?.kind==='company' ? anchor.id : undefined),
    label:current?.label ?? '',ratio:current?.ratio ?? '',subscribed:current?.subscribed ?? '',paid:current?.paid ?? '',
    starts_on:current?.starts_on ?? null,ends_on:current?.ends_on ?? null,
    project_id:current?.project_id ?? null,note:current?.note ?? '',archived:props.archive ?? current?.archived ?? false});
  change.value = emptyChange();
  requestId = newKey();
}, {immediate:true});
watch([open,()=>fields.from_id,()=>fields.to_id], ([visible,from,to])=>{
  if (visible) emit('participants',[from,to].filter((id):id is number=>id!==undefined));
});
function changeType() {
  if (fields.from_id && !fromChoices.value.some(entity => entity.id === fields.from_id)) fields.from_id=undefined;
  if (fields.type !== 'shareholding') {
    fields.ratio='';
    fields.subscribed='';
    fields.paid='';
  }
}

async function save() {
  if (!valid.value || saving.value) return;
  saving.value = true;
  try {
    const item=props.relation;
    const values={...fields,starts_on:fields.starts_on || null,ends_on:fields.ends_on || null,project_id:fields.project_id ?? null};
    let result:RegistryRelation;
    if (item) {
      const patch=Object.fromEntries(Object.entries(values).filter(([key,value]) => {
        const previous = item[key as keyof RegistryRelation];
        return (previous ?? (typeof value==='boolean' ? false : typeof value==='string' ? '' : null)) !== value;
      }));
      result=await api<RegistryRelation>(relationPath(item.id),{method:'PATCH',data:{fields:patch,change:change.value}});
    } else result=await api<RegistryRelation>(relationPath(),{data:{fields:values,change:change.value,request_id:requestId}});
    open.value=false;
    emit('saved',result);
    ElMessage.success('已保存关系');
  } catch (reason) { fail(reason); }
  finally { saving.value=false; }
}
</script>

<template>
  <el-dialog v-model="open" :title="archive !== undefined ? archive ? '停用关系' : '恢复关系' : relation ? '编辑关系' : '新增关系'"
    width="min(94vw,660px)" :close-on-click-modal="false" :close-on-press-escape="!saving" :show-close="!saving">
    <el-form label-position="top" class="form-grid" :disabled="saving" @submit.prevent="save">
      <template v-if="archive===undefined">
        <el-form-item label="关系类型" required class="span-all"><el-select v-model="fields.type" aria-label="关系类型" class="field-control" @change="changeType">
          <el-option v-for="(item,key) in relations" :key="key" :value="key" :label="item.label" />
        </el-select></el-form-item>
        <el-form-item :label="definition.from" required><el-select v-model="fields.from_id" filterable
          :aria-label="definition.from" placeholder="选择已建档主体或人员" class="field-control">
          <el-option v-for="item in fromChoices" :key="item.id" :value="item.id" :disabled="item.id===fields.to_id"
            :label="item.name+' · '+entityLabel(item)+(item.note && item.kind==='person' ? ' · '+item.note.slice(0,24) : '')" />
        </el-select></el-form-item>
        <el-form-item :label="definition.to" required><el-select v-model="fields.to_id" filterable
          :aria-label="definition.to" placeholder="选择已建档公司" class="field-control">
          <el-option v-for="item in toChoices" :key="item.id" :value="item.id" :disabled="item.id===fields.from_id" :label="item.name" />
        </el-select></el-form-item>
        <el-form-item v-if="fields.type!=='shareholding' && fields.type!=='legal_representative'"
          :label="fields.type==='position' ? '职务' : '关系名称'" :required="['position','other'].includes(fields.type)" class="span-all">
          <TextField v-model="fields.label" :label="fields.type==='position' ? '职务' : '关系名称'" :maxlength="200" />
        </el-form-item>
        <template v-if="fields.type==='shareholding'">
          <el-form-item label="持股比例（%）"><TextField v-model="fields.ratio" label="持股比例" placeholder="如 60" :maxlength="16" /></el-form-item>
          <el-form-item label="认缴出资"><TextField v-model="fields.subscribed" label="认缴出资" :maxlength="200" /></el-form-item>
          <el-form-item label="实缴出资"><TextField v-model="fields.paid" label="实缴出资" :maxlength="200" /></el-form-item>
        </template>
        <el-form-item label="关系开始"><el-date-picker v-model="fields.starts_on" value-format="YYYY-MM-DD" aria-label="关系开始" class="field-control" /></el-form-item>
        <el-form-item label="关系结束"><el-date-picker v-model="fields.ends_on" value-format="YYYY-MM-DD" aria-label="关系结束" class="field-control" /></el-form-item>
        <el-form-item v-if="definition.group==='business' || fields.project_id" label="关联项目" class="span-all">
          <el-select v-model="fields.project_id" filterable clearable aria-label="关联项目" class="field-control" placeholder="选择确认有关的项目">
            <el-option v-for="project in linkedProjects" :key="project.id" :value="project.id" :label="projectOptionLabel(project)" />
          </el-select>
        </el-form-item>
        <el-form-item label="关系备注" class="span-all"><el-input v-model="fields.note" type="textarea" :rows="2" :maxlength="4000" aria-label="关系备注" /></el-form-item>
      </template>
      <RegistryChangeFields v-model="change" :evidence="evidence" />
    </el-form>
    <template #footer><el-button :disabled="saving" @click="open=false">取消</el-button>
      <el-button :type="archive?'danger':'primary'" :loading="saving" :disabled="!valid" @click="save">
        {{ archive===undefined ? '保存关系' : archive ? '确认停用' : '恢复关系' }}
      </el-button>
    </template>
  </el-dialog>
</template>
