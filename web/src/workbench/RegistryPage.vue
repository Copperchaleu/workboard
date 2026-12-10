<script setup lang="ts">
import { computed, reactive, ref, shallowRef, watch } from 'vue';
import { Aim, Connection, Plus } from '@element-plus/icons-vue';
import { api, fail, messageOf, revision } from './client';
import RegistryArchive from './RegistryArchive.vue';
import RegistryCompanyInfo from './RegistryCompanyInfo.vue';
import RegistryEntityEditor from './RegistryEntityEditor.vue';
import RegistryEntityList from './RegistryEntityList.vue';
import RegistryGraph from './RegistryGraph.vue';
import RegistryHistory from './RegistryHistory.vue';
import RegistryRelationDetails from './RegistryRelationDetails.vue';
import RegistryRelationEditor from './RegistryRelationEditor.vue';
import RegistryTianyan from './RegistryTianyan.vue';
import { entityLabel, entityPath, evidenceOptions, filesPath, registryHref, registryPath, registryTabs,
  relationGroups, relationLabel, relations, stamp, type EntityKind, type RegistryChange, type RegistryEntity, type RegistryFile,
  type RegistryListFilters, type RegistryLocation, type RegistryRelation, type RegistrySection, type RegistryTab,
  type RegistryView, type RelationGroup } from './registry';

const props=defineProps<{entityId?:number; section?:string; tab?:RegistryTab; asOf?:string; focusId?:number}>();
const blank:RegistryView={entities:[],relations:[],as_of:null};
const live=shallowRef<RegistryView>(blank);
const historic=shallowRef<RegistryView>();
const activeTab=computed<RegistryTab>(()=>props.tab ?? (props.asOf || props.focusId!==undefined ? 'graph' : 'companies'));
const listKind=computed<EntityKind>(()=>activeTab.value==='people' ? 'person' : 'company');
const listFilters=reactive<Record<EntityKind,RegistryListFilters>>({
  company:{query:'',category:'all',includeArchived:false,page:1},
  person:{query:'',category:'all',includeArchived:false,page:1},
});
const graphLocation=computed<RegistryLocation>(()=>({tab:'graph',asOf:props.asOf,focusId:props.focusId}));
const asOf=computed({
  get:()=>props.asOf,
  set:date=>changeGraph({asOf:date || undefined}),
});
const busy=ref(true);
const error=ref('');
const historicError=ref('');
const historicBusy=ref(false);
const reloadKey=ref(0);
const auxKey=ref(0);
const edgeOpen=ref(false);
const showRelationsArchived=ref(false);
const includeRelated=ref(false);
const layer=ref<''|RelationGroup>('');
const viewStyle=ref<'graph'|'table'>('graph');
const depth=ref(1);
const selectedRelationId=ref<number>();
const editorOpen=ref(false);
const editor=shallowRef<{kind:EntityKind;entity?:RegistryEntity;archive?:boolean;seed?:Partial<RegistryEntity>;source?:string;sourceNote?:string}>({kind:'company'});
const relationOpen=ref(false);
const relationEditor=shallowRef<{relation?:RegistryRelation;initialEntity?:RegistryEntity;archive?:boolean}>({});
const tianyanOpen=ref(false);
const tianyanEntity=shallowRef<RegistryEntity>();
const cache=shallowRef(new Map<number,RegistryFile[]>());
const history=shallowRef<RegistryChange[]>([]);
const detailLoading=ref(false);
const detailError=ref('');
const filesFetching=new Map<number,Promise<RegistryFile[]>>();
const layers=[{label:'全部关系',value:''},...Object.entries(relationGroups).map(([value,label])=>({value,label}))];

const visible=computed(()=>asOf.value ? historic.value ?? blank : live.value);
const entities=computed(()=>new Map(visible.value.entities.map(entity=>[entity.id,entity])));
const allEntities=computed(()=>new Map(live.value.entities.map(entity=>[entity.id,entity])));
const selected=computed(()=>props.entityId===undefined ? undefined : entities.value.get(props.entityId));
const returnTab=computed<RegistryTab>(()=>props.tab ?? (activeTab.value==='graph' ? 'graph' : selected.value?.kind==='person' ? 'people' : 'companies'));
const profileLocation=computed<RegistryLocation>(()=>returnTab.value==='graph' ? graphLocation.value : {tab:returnTab.value});
const profileEntityId=computed(()=>selected.value?.id);
const profileLoading=computed(()=>asOf.value ? historicBusy.value : busy.value);
const profileError=computed(()=>asOf.value ? historicError.value : error.value);
const detailTab=computed<RegistrySection>({
  get:()=>{
    const section=props.section;
    if (section==='relations' || section==='history') return section;
    if (selected.value?.kind==='company' && section==='files') return section;
    return 'information';
  },
  set:section=>{ window.location.hash=registryHref(props.entityId,section,profileLocation.value); },
});
const selectedEdge=computed(()=>visible.value.relations.find(relation=>relation.id===selectedRelationId.value));
const selectedFiles=computed(()=>props.entityId===undefined ? [] : cache.value.get(props.entityId) ?? []);
const editorEvidence=computed(()=>editor.value.entity ? evidenceOptions(cache.value.get(editor.value.entity.id) ?? []) : []);
const evidenceByEntity=computed(()=>new Map([...cache.value.entries()].map(([id,files])=>[id,
  evidenceOptions(files).map(item=>({...item,label:(allEntities.value.get(id)?.name ?? '')+' · '+item.label}))])));
const entityRelations=computed(()=> selected.value ? visible.value.relations.filter(edge =>
  (edge.from_id===selected.value?.id || edge.to_id===selected.value?.id) && (showRelationsArchived.value || !edge.archived)) : []);
const evidencePending=computed(()=>editor.value.entity ? !cache.value.has(editor.value.entity.id) && editor.value.entity.kind==='company' : false);

const graphEntities=computed(()=>visible.value.entities.filter(node=>!node.archived)
  .sort((left,right)=>left.name.localeCompare(right.name,'zh-CN')));
const graph=computed(()=>{
  const active=graphEntities.value;
  const focus=active.find(node=>node.id===props.focusId);
  const eligible=new Set(active.filter(node=>node.managed || node.kind==='person' || includeRelated.value || node.id===focus?.id).map(node=>node.id));
  const candidates=visible.value.relations.filter(edge=>edge.active && eligible.has(edge.from_id) && eligible.has(edge.to_id)
    && (!layer.value || relations[edge.type].group===layer.value));
  const ids=new Set<number>(focus ? [focus.id] : active.filter(node=>node.kind==='company' && node.managed).map(node=>node.id));
  if (!focus) {
    const managed=new Set(ids);
    for (const edge of candidates) {
      if (!managed.has(edge.from_id) && !managed.has(edge.to_id)) continue;
      ids.add(edge.from_id); ids.add(edge.to_id);
    }
  } else {
    for (let hop=0;hop<depth.value;hop++) {
      const previous=new Set(ids);
      for (const edge of candidates) {
        if (!previous.has(edge.from_id) && !previous.has(edge.to_id)) continue;
        ids.add(edge.from_id); ids.add(edge.to_id);
      }
      if (ids.size===previous.size) break;
    }
  }
  const hasMore=Boolean(focus && candidates.some(edge=>ids.has(edge.from_id)!==ids.has(edge.to_id)));
  return {focus:focus?.id,hasMore,nodes:active.filter(node=>ids.has(node.id)).sort((a,b)=>Number(Boolean(b.managed))-Number(Boolean(a.managed))
    || a.name.localeCompare(b.name,'zh-CN')),edges:candidates.filter(edge=>ids.has(edge.from_id) && ids.has(edge.to_id))};
});
const graphLabels=computed(()=>[...new Set(graph.value.edges.map(edge=>relations[edge.type].group))]);
const graphFocus=computed({
  get:()=>graph.value.focus,
  set:id=>changeGraph({focusId:typeof id==='number' ? id : undefined}),
});

watch([reloadKey,revision], async (_values,_previous,onCleanup)=>{
  const request=new AbortController();
  onCleanup(()=>request.abort());
  busy.value=true; error.value='';
  try { live.value=await api<RegistryView>(registryPath,{signal:request.signal}); }
  catch (reason) { if (!request.signal.aborted) error.value=messageOf(reason); }
  finally { if (!request.signal.aborted) busy.value=false; }
},{immediate:true});
watch([asOf,reloadKey], async ([date],_previous,onCleanup)=>{
  historic.value=undefined; historicError.value='';
  historicBusy.value=Boolean(date);
  if (!date) return;
  const request=new AbortController();
  onCleanup(()=>request.abort());
  try {
    const found=await api<RegistryView>(registryPath+'?as_of='+encodeURIComponent(date),{signal:request.signal});
    if (!request.signal.aborted) historic.value=found;
  } catch (reason) { if (!request.signal.aborted) historicError.value=messageOf(reason); }
  finally { if (!request.signal.aborted) historicBusy.value=false; }
},{immediate:true});
function loadFiles(id:number, force=false) {
  const cached=cache.value.get(id);
  if (!force && cached) return Promise.resolve(cached);
  const pending=filesFetching.get(id);
  if (pending && !force) return pending;
  const request=api<RegistryFile[]>(filesPath(id)).then(items=>{
    if (filesFetching.get(id)===request) cache.value=new Map(cache.value).set(id,items);
    return items;
  }).finally(()=>{
    if (filesFetching.get(id)===request) filesFetching.delete(id);
  });
  filesFetching.set(id,request);
  return request;
}
watch([profileEntityId,auxKey], async ([id],_previous,onCleanup)=>{
  history.value=[]; detailError.value=''; detailLoading.value=false;
  if (id===undefined) return;
  const controller=new AbortController();
  onCleanup(()=>controller.abort());
  detailLoading.value=true;
  const tasks:Promise<unknown>[]=[
    api<RegistryChange[]>(entityPath(id)+'/history',{signal:controller.signal}).then(rows=>{if(!controller.signal.aborted) history.value=rows;}),
  ];
  if (selected.value?.kind==='company') tasks.push(loadFiles(id,true));
  const outcomes=await Promise.allSettled(tasks);
  if (!controller.signal.aborted) {
    detailLoading.value=false;
    const rejected=outcomes.find(item=>item.status==='rejected');
    if (rejected?.status==='rejected') detailError.value=messageOf(rejected.reason);
  }
},{immediate:true});
watch([()=>props.entityId,activeTab],()=>{
  showRelationsArchived.value=false;
  edgeOpen.value=false;
  editorOpen.value=false;
  relationOpen.value=false;
  tianyanOpen.value=false;
  window.scrollTo(0,0);
},{flush:'post'});
watch(()=>props.focusId,id=>{
  depth.value=1;
  edgeOpen.value=false;
  if (id!==undefined && props.entityId===undefined) viewStyle.value='graph';
});
watch(asOf,(date,previous)=>{
  edgeOpen.value=false;
  if (previous && !date) reloadKey.value++;
});

function changeGraph(changes:Pick<RegistryLocation,'focusId'|'asOf'>) {
  window.location.hash=registryHref(undefined,undefined,{...graphLocation.value,...changes});
}
function selectEdge(id:number) {
  selectedRelationId.value=id;
  edgeOpen.value=true;
}
function editEntity(kind:EntityKind, item?:RegistryEntity, archive?:boolean) {
  editor.value={kind,entity:item,archive};
  editorOpen.value=true;
  if (item?.kind==='company') void loadFiles(item.id).catch(fail);
}
function useTianyan(item?:RegistryEntity) {
  tianyanEntity.value=item;
  tianyanOpen.value=true;
}
function useReference(fields:Partial<RegistryEntity>, when:string) {
  const item=tianyanEntity.value;
  editor.value={kind:'company',entity:item,seed:fields,source:'天眼查',sourceNote:'查询于 '+stamp(when)};
  editorOpen.value=true;
  if (item) void loadFiles(item.id).catch(fail);
}
function saveEntity(item:RegistryEntity) {
  if (!item.managed && item.kind==='company') includeRelated.value=true;
  if (item.archived) listFilters[item.kind].includeArchived=true;
  reloadKey.value++;
  auxKey.value++;
}
function editRelation(item?:RegistryRelation, archive?:boolean) {
  const focusedId=graph.value.focus;
  const initialEntity=selected.value ?? (focusedId===undefined ? undefined : entities.value.get(focusedId));
  relationEditor.value={relation:item,archive,initialEntity};
  edgeOpen.value=false;
  relationOpen.value=true;
  ensureEvidence(item ? [item.from_id,item.to_id] : initialEntity ? [initialEntity.id] : []);
}
function ensureEvidence(ids:number[]) {
  for (const id of ids) {
    if (allEntities.value.get(id)?.kind==='company') void loadFiles(id).catch(fail);
  }
}
function saveRelation() { reloadKey.value++; auxKey.value++; }
function counterpart(edge:RegistryRelation) {
  return entities.value.get(edge.from_id===props.entityId ? edge.to_id : edge.from_id);
}
function onArchiveFiles() { auxKey.value++; }
</script>

<template>
  <article v-if="entityId===undefined" class="page registry-page" v-loading="busy && !live.entities.length">
    <header class="page-heading"><h1>工商管理</h1></header>
    <nav class="detail-tabs" aria-label="工商管理选项卡">
      <a v-for="(label,view) in registryTabs" :key="view" :aria-current="activeTab===view ? 'page' : undefined"
        :href="registryHref(undefined,undefined,view==='graph' && activeTab==='graph' ? graphLocation : {tab:view})">{{ label }}</a>
    </nav>
    <el-alert v-if="error || (activeTab==='graph' && historicError)" type="error" :title="error || historicError" show-icon :closable="false">
      <el-button size="small" @click="reloadKey++">重试</el-button>
    </el-alert>
    <RegistryEntityList v-if="activeTab!=='graph'" :key="listKind" v-model="listFilters[listKind]" :kind="listKind" :data="live"
      @create="editEntity(listKind)" @reference="useTianyan()" />
    <section v-else class="panel stack registry-graph" aria-label="关系图谱" v-loading="historicBusy">
      <header class="panel-title">
        <h2>{{ graph.focus ? '主体关系图' : '公司关系总图' }}</h2>
        <div class="actions">
          <el-segmented v-model="viewStyle" :options="[{label:'图谱',value:'graph'},{label:'关系表',value:'table'}]" aria-label="关系展示" size="small" />
          <el-button v-if="!asOf" size="small" :icon="Connection" @click="editRelation()">新增关系</el-button>
        </div>
      </header>
      <div class="actions graph-filters">
        <el-select v-model="graphFocus" filterable clearable placeholder="聚焦主体" aria-label="聚焦主体" size="small" class="registry-focus-control">
          <template #prefix><el-icon><Aim /></el-icon></template>
          <el-option v-for="entity in graphEntities" :key="entity.id" :value="entity.id" :label="entity.name+' · '+entityLabel(entity)" />
        </el-select>
        <el-segmented v-model="layer" :options="layers" size="small" aria-label="关系图谱类型" />
        <el-date-picker v-model="asOf" type="date" value-format="YYYY-MM-DD" placeholder="按日期回看" aria-label="按日期回看" size="small" />
        <el-checkbox v-model="includeRelated">显示关联公司</el-checkbox>
      </div>
      <div v-if="graph.focus || asOf" class="actions">
        <el-button v-if="graph.focus" size="small" @click="changeGraph({focusId:undefined})">返回总图</el-button>
        <el-button v-if="graph.focus && graph.hasMore" size="small" @click="depth++">展开下一层</el-button>
        <el-button v-if="graph.focus && depth>1" size="small" @click="depth=1">仅看直接关系</el-button>
        <el-tag v-if="asOf" type="info" size="small" disable-transitions>回看 {{ asOf }}</el-tag>
        <el-button v-if="asOf" link type="primary" @click="asOf=undefined">返回当前</el-button>
      </div>
      <template v-if="viewStyle==='graph'">
        <RegistryGraph :nodes="graph.nodes" :edges="graph.edges" :focus="graph.focus" :location="graphLocation"
          :selected-edge="edgeOpen ? selectedRelationId : undefined" @edge="selectEdge" />
        <div v-if="graphLabels.length" class="registry-legend" aria-label="关系图例">
          <span v-for="group in graphLabels" :key="group" :class="group">{{ relationGroups[group] }}</span>
        </div>
      </template>
      <el-table v-else :data="graph.edges" empty-text="当前范围内暂无关系" size="small">
        <el-table-column label="关系起点" min-width="135"><template #default="{row}">{{ entities.get(row.from_id)?.name || '—' }}</template></el-table-column>
        <el-table-column label="关系" min-width="106"><template #default="{row}"><el-button link type="primary" @click="selectEdge(row.id)">{{ relationLabel(row as RegistryRelation) }}</el-button></template></el-table-column>
        <el-table-column label="关系终点" min-width="135"><template #default="{row}">{{ entities.get(row.to_id)?.name || '—' }}</template></el-table-column>
      </el-table>
    </section>
  </article>

  <article v-else class="page registry-profile" aria-label="主体档案" v-loading="profileLoading && !selected">
    <a class="back-link" :href="registryHref(undefined,undefined,profileLocation)">‹ 返回{{ registryTabs[returnTab] }}</a>
    <el-alert v-if="profileError" type="error" :title="profileError" :closable="false" show-icon>
      <el-button size="small" @click="reloadKey++">重试</el-button>
    </el-alert>
    <template v-if="selected">
      <header class="page-heading registry-profile-heading">
        <div>
          <h1>{{ selected.name }}</h1>
          <div class="actions registry-profile-status">
            <el-tag size="small" :type="selected.archived ? 'info' : 'primary'">{{ selected.archived ? '已停用' : entityLabel(selected) }}</el-tag>
            <el-tag v-if="asOf" size="small" type="info">回看 {{ asOf }}</el-tag>
            <span v-if="selected.name_from_current" class="muted">按当前档案名称定位</span>
          </div>
        </div>
        <div v-if="!asOf" class="actions">
          <el-button v-if="selected.kind==='company'" size="small" @click="useTianyan(selected)">天眼查资料</el-button>
          <el-button v-if="!selected.archived" size="small" type="primary" @click="editEntity(selected.kind,selected)">编辑档案</el-button>
          <el-button size="small" :type="selected.archived ? 'primary' : 'danger'" plain
            @click="editEntity(selected.kind,selected,!selected.archived)">{{ selected.archived ? '恢复档案' : '停用档案' }}</el-button>
        </div>
      </header>
      <section class="panel stack" aria-label="档案内容">
        <el-alert v-if="detailError" type="error" :title="detailError" :closable="false" show-icon>
          <el-button size="small" @click="auxKey++">重试</el-button>
        </el-alert>
        <el-tabs v-model="detailTab">
          <el-tab-pane name="information" :label="selected.kind==='company' ? '工商信息' : '人员信息'">
            <RegistryCompanyInfo v-if="selected.kind==='company'" :key="selected.id" :company="selected" :entities="entities"
              :relations="visible.relations" :location="profileLocation" />
            <dl v-else class="registry-information">
              <div><dt>姓名</dt><dd>{{ selected.name }}</dd></div>
              <div><dt>别名</dt><dd>{{ selected.aliases?.join('、') || '—' }}</dd></div>
              <div v-for="(text,key) in selected.custom_fields" :key="key"><dt>{{ key }}</dt><dd>{{ text || '—' }}</dd></div>
              <div v-if="selected.note" class="information-wide"><dt>备注</dt><dd>{{ selected.note }}</dd></div>
            </dl>
          </el-tab-pane>
          <el-tab-pane name="relations" :label="selected.kind==='company' ? '工商关系' : '持股与任职'">
            <div class="stack">
              <div class="actions"><el-button v-if="!asOf && !selected.archived" size="small" type="primary" :icon="Plus" @click="editRelation()">新增关系</el-button>
                <el-checkbox v-model="showRelationsArchived">含已停用关系</el-checkbox></div>
              <el-table :data="entityRelations" empty-text="暂无登记关系" size="small">
                <el-table-column label="关联方" min-width="145"><template #default="{row}">
                  <a v-if="counterpart(row as RegistryRelation)" :href="registryHref(counterpart(row as RegistryRelation)?.id,'relations',profileLocation)">{{ counterpart(row as RegistryRelation)?.name }}</a>
                  <span v-else>—</span></template></el-table-column>
                <el-table-column label="关系" min-width="110"><template #default="{row}">{{ relationLabel(row as RegistryRelation) }}</template></el-table-column>
                <el-table-column label="开始" prop="starts_on" min-width="110" />
                <el-table-column label="结束" prop="ends_on" min-width="110" />
                <el-table-column label="状态" min-width="79"><template #default="{row}">{{ row.archived ? '已停用' : row.active ? '有效' : '历史或待生效' }}</template></el-table-column>
                <el-table-column v-if="!asOf" label="操作" min-width="110"><template #default="{row}">
                  <el-button link type="primary" @click="editRelation(row as RegistryRelation)">编辑</el-button>
                  <el-button link @click="editRelation(row as RegistryRelation,!row.archived)">{{ row.archived ? '恢复' : '停用' }}</el-button>
                </template></el-table-column>
              </el-table>
            </div>
          </el-tab-pane>
          <el-tab-pane v-if="selected.kind==='company'" name="files" label="公司文件" lazy>
            <RegistryArchive :key="selected.id" :company-id="selected.id" :files="selectedFiles" :readonly="Boolean(asOf || selected.archived)"
              v-loading="detailLoading" @changed="onArchiveFiles" />
          </el-tab-pane>
          <el-tab-pane name="history" label="变更历史" lazy>
            <RegistryHistory :key="selected.id" :changes="history" :entities="live.entities" v-loading="detailLoading" />
          </el-tab-pane>
        </el-tabs>
      </section>
    </template>
    <div v-else-if="!profileLoading && !profileError" class="panel stack">
      <h1>{{ asOf ? '该日期暂无档案' : '主体档案未找到' }}</h1>
      <div v-if="asOf && allEntities.has(entityId)"><a :href="registryHref(entityId,undefined,{...profileLocation,asOf:undefined})">查看当前档案</a></div>
    </div>
  </article>

  <el-drawer v-model="edgeOpen" title="关系详情" size="min(100%, 480px)" append-to-body>
    <RegistryRelationDetails v-if="selectedEdge" :relation="selectedEdge" :entities="entities" :location="graphLocation"
      @edit="editRelation(selectedEdge)" @archive="editRelation(selectedEdge,!selectedEdge.archived)" />
  </el-drawer>
  <RegistryEntityEditor v-model="editorOpen" :kind="editor.kind" :entity="editor.entity" :seed="editor.seed"
    :source="editor.source" :source-note="editor.sourceNote" :archive="editor.archive" :evidence="evidencePending ? [] : editorEvidence"
    :entities="allEntities" :relations="live.relations" @saved="saveEntity" />
  <RegistryRelationEditor v-model="relationOpen" :relation="relationEditor.relation" :initial-entity="relationEditor.initialEntity"
    :archive="relationEditor.archive" :entities="live.entities"
    :evidence-by-entity="evidenceByEntity" @saved="saveRelation" @participants="ensureEvidence" />
  <RegistryTianyan v-model="tianyanOpen" :entity="tianyanEntity" @use="useReference" />
</template>

<style scoped>
.registry-graph { gap:11px; }
.registry-focus-control { width:min(100%,240px); }
.graph-filters :deep(.el-date-editor) { width:140px; }
.graph-filters .el-checkbox { margin-right:0; }
.registry-profile-heading { flex-wrap:wrap; }
.registry-profile-status { margin-top:7px; }
.registry-profile :deep(.el-tabs__header) { margin-bottom:12px; }
.registry-legend { display:flex; flex-wrap:wrap; gap:5px 12px; font-size:.84rem; color:var(--subtle); }
.registry-legend span { display:inline-flex; align-items:center; gap:5px; }
.registry-legend span::before { content:''; width:14px; height:2px; background:currentColor; }
.registry-legend .equity { color:#12685c; }
.registry-legend .people { color:#5a42b1; }
.registry-legend .branch { color:#945716; }
.registry-information dt { color:var(--subtle); font-weight:650; }
.registry-information dd { overflow-wrap:anywhere; margin:0; white-space:pre-wrap; }
.registry-information { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); margin:0; gap:0 18px; }
.registry-information > div { display:grid; grid-template-columns:minmax(98px,33%) minmax(0,1fr); gap:10px;
  padding:9px 0; border-bottom:1px solid var(--stroke); }
.registry-information .information-wide { grid-column:1/-1; grid-template-columns:110px minmax(0,1fr); }
@media(max-width:670px) {
  .graph-filters :deep(.el-segmented__item) { padding-inline:6px; }
  .registry-information { grid-template-columns:minmax(0,1fr); }
  .registry-information .information-wide { grid-template-columns:minmax(98px,33%) minmax(0,1fr); }
}
</style>
