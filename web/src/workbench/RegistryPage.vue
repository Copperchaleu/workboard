<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue';
import { Connection, OfficeBuilding, Plus, Search, User } from '@element-plus/icons-vue';
import { api, fail, loadSettings, messageOf, revision } from './client';
import RegistryArchive from './RegistryArchive.vue';
import RegistryEntityEditor from './RegistryEntityEditor.vue';
import RegistryGraph from './RegistryGraph.vue';
import RegistryHistory from './RegistryHistory.vue';
import RegistryRelationDetails from './RegistryRelationDetails.vue';
import RegistryRelationEditor from './RegistryRelationEditor.vue';
import RegistryTianyan from './RegistryTianyan.vue';
import { companyFields, entityLabel, entityPath, evidenceOptions, filesPath, registryPath,
  relationGroups, relationLabel, relations, stamp, type EntityKind, type RegistryChange, type RegistryEntity, type RegistryFile,
  type RegistryProject, type RegistryRelation, type RegistryView, type RelationGroup, type RelationType } from './registry';
import { projectHref } from './types';

const blank:RegistryView={entities:[],relations:[],as_of:null};
const live=shallowRef<RegistryView>(blank);
const historic=shallowRef<RegistryView>();
const asOf=ref<string>();
const busy=ref(true);
const error=ref('');
const historicError=ref('');
const historicBusy=ref(false);
const reloadKey=ref(0);
const auxKey=ref(0);
const directoryOpen=ref(false);
const detailOpen=ref(false);
const edgeOpen=ref(false);
const narrow=ref(false);
const scope=ref<'managed'|'related'|'people'>('managed');
const directorySearch=ref('');
const showArchived=ref(false);
const showRelationsArchived=ref(false);
const includeRelated=ref(false);
const layer=ref<''|RelationGroup>('');
const viewStyle=ref<'graph'|'table'>('graph');
const depth=ref(1);
const focusId=ref<number>();
const selectedId=ref<number>();
const selectedRelationId=ref<number>();
const detailTab=ref('information');
const editorOpen=ref(false);
const editor=shallowRef<{kind:EntityKind;entity?:RegistryEntity;archive?:boolean;seed?:Partial<RegistryEntity>;source?:string;sourceNote?:string}>({kind:'company'});
const relationOpen=ref(false);
const relationEditor=shallowRef<{relation?:RegistryRelation;initialEntity?:RegistryEntity;initialType?:RelationType;archive?:boolean}>({});
const tianyanOpen=ref(false);
const tianyanEntity=shallowRef<RegistryEntity>();
const cache=shallowRef(new Map<number,RegistryFile[]>());
const history=shallowRef<RegistryChange[]>([]);
const companyProjects=shallowRef<RegistryProject[]>([]);
const detailLoading=ref(false);
const detailError=ref('');
const filesFetching=new Map<number,Promise<RegistryFile[]>>();
const layers=[{label:'全部关系',value:''},{label:'股权',value:'equity'},{label:'任职',value:'people'},{label:'业务往来',value:'business'}];
const directoryScopes=[{label:'管理主体',value:'managed'},{label:'关联公司',value:'related'},{label:'人员',value:'people'}];
const mobile=window.matchMedia('(max-width: 1160px)');
const setWidth=()=>{narrow.value=mobile.matches;};
onMounted(() => { setWidth(); mobile.addEventListener('change',setWidth); });
onBeforeUnmount(() => mobile.removeEventListener('change',setWidth));

const visible=computed(()=>asOf.value ? historic.value ?? blank : live.value);
const entities=computed(()=>new Map(visible.value.entities.map(entity=>[entity.id,entity])));
const allEntities=computed(()=>new Map(live.value.entities.map(entity=>[entity.id,entity])));
const selected=computed(()=>selectedId.value===undefined ? undefined : entities.value.get(selectedId.value));
const selectedEdge=computed(()=>visible.value.relations.find(relation=>relation.id===selectedRelationId.value));
const selectedFiles=computed(()=>selectedId.value===undefined ? [] : cache.value.get(selectedId.value) ?? []);
const editorEvidence=computed(()=>editor.value.entity ? evidenceOptions(cache.value.get(editor.value.entity.id) ?? []) : []);
const evidenceByEntity=computed(()=>new Map([...cache.value.entries()].map(([id,files])=>[id,
  evidenceOptions(files).map(item=>({...item,label:(allEntities.value.get(id)?.name ?? '')+' · '+item.label}))])));
const directory=computed(()=>{
  const search=directorySearch.value.trim().normalize('NFC').toLocaleLowerCase();
  return visible.value.entities.filter(entity => (showArchived.value || !entity.archived)
    && (scope.value==='people' ? entity.kind==='person' : entity.kind==='company' && Boolean(entity.managed)===(scope.value==='managed'))
    && (!search || [entity.name,entity.credit_code,...(entity.aliases ?? [])].some(value=>value?.normalize('NFC').toLocaleLowerCase().includes(search))))
    .sort((a,b)=>a.name.localeCompare(b.name,'zh-CN'));
});
const entityRelations=computed(()=> selected.value ? visible.value.relations.filter(edge =>
  (edge.from_id===selected.value?.id || edge.to_id===selected.value?.id) && (showRelationsArchived.value || !edge.archived)) : []);
const legalRepresentatives=computed(()=>selected.value ? visible.value.relations.filter(edge =>
  edge.active && edge.type==='legal_representative' && edge.to_id===selected.value?.id)
  .map(edge=>entities.value.get(edge.from_id)).filter((person):person is RegistryEntity=>Boolean(person && !person.archived)) : []);
const evidencePending=computed(()=>editor.value.entity ? !cache.value.has(editor.value.entity.id) && editor.value.entity.kind==='company' : false);

const graph=computed(()=>{
  const active=visible.value.entities.filter(node=>!node.archived);
  const focus=active.find(node=>node.id===focusId.value);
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
});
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
watch([selectedId,detailOpen,auxKey], async ([id,opened],_previous,onCleanup)=>{
  history.value=[]; companyProjects.value=[]; detailError.value=''; detailLoading.value=false;
  const entity=id===undefined ? undefined : allEntities.value.get(id);
  if (!opened || !entity) return;
  const controller=new AbortController();
  onCleanup(()=>controller.abort());
  detailLoading.value=true;
  const tasks=[
    api<RegistryChange[]>(entityPath(entity.id)+'/history',{signal:controller.signal}).then(rows=>{if(!controller.signal.aborted) history.value=rows;}),
    ...(entity.kind==='company' ? [
      loadFiles(entity.id,true),
      api<RegistryProject[]>(entityPath(entity.id)+'/projects',{signal:controller.signal}).then(rows=>{if(!controller.signal.aborted) companyProjects.value=rows;}),
    ] : []),
  ];
  const outcomes=await Promise.allSettled(tasks);
  if (!controller.signal.aborted) {
    detailLoading.value=false;
    const rejected=outcomes.find(item=>item.status==='rejected');
    if (rejected?.status==='rejected') detailError.value=messageOf(rejected.reason);
  }
});

function selectNode(id:number, setFocus=false) {
  selectedId.value=id;
  selectedRelationId.value=undefined;
  edgeOpen.value=false;
  if (setFocus) { focusId.value=id; depth.value=1; directoryOpen.value=false; }
  if (narrow.value && !setFocus) openDetail();
}
function selectEdge(id:number) {
  selectedRelationId.value=id;
  if (narrow.value) { detailOpen.value=false; edgeOpen.value=true; }
}
function openDetail(tab='information') {
  if (!selected.value) return;
  detailTab.value=tab;
  showRelationsArchived.value=false;
  detailOpen.value=true;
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
  selectedId.value=item.id;
  selectedRelationId.value=undefined;
  scope.value=item.kind==='person' ? 'people' : item.managed ? 'managed' : 'related';
  if (!item.managed && item.kind==='company') includeRelated.value=true;
  if (item.archived) showArchived.value=true;
  reloadKey.value++;
  auxKey.value++;
  if (item.managed) void loadSettings().catch(fail);
}
function editRelation(item?:RegistryRelation, archive?:boolean, initialType?:RelationType) {
  relationEditor.value={relation:item,archive,initialEntity:selected.value,initialType};
  relationOpen.value=true;
  ensureEvidence(item ? [item.from_id,item.to_id] : selected.value ? [selected.value.id] : []);
}
function ensureEvidence(ids:number[]) {
  for (const id of ids) {
    if (allEntities.value.get(id)?.kind==='company') void loadFiles(id).catch(fail);
  }
}
function saveRelation() { reloadKey.value++; auxKey.value++; }
function counterpart(edge:RegistryRelation) {
  return entities.value.get(edge.from_id===selectedId.value ? edge.to_id : edge.from_id);
}
function onArchiveFiles() { auxKey.value++; }
</script>

<template>
  <article class="page registry-page" v-loading="busy && !live.entities.length">
    <header class="page-heading">
      <div><h1>工商管理</h1></div>
      <div class="actions registry-actions">
        <el-button class="registry-directory-trigger" @click="directoryOpen=!directoryOpen" :aria-expanded="directoryOpen">主体目录</el-button>
        <el-button v-if="!asOf" :icon="Search" @click="useTianyan()">天眼查资料</el-button>
        <el-button v-if="!asOf" :icon="User" @click="editEntity('person')">新增人员</el-button>
        <el-button v-if="!asOf" type="primary" :icon="Plus" @click="editEntity('company')">新增公司</el-button>
      </div>
    </header>
    <el-alert v-if="error || historicError" type="error" :title="error || historicError" show-icon :closable="false">
      <el-button size="small" @click="reloadKey++">重试</el-button>
    </el-alert>
    <div class="registry-workspace">
      <aside class="panel stack registry-directory" :class="{'on-mobile':directoryOpen}" aria-label="主体目录">
        <header class="panel-title"><h2>主体目录</h2></header>
        <el-input v-model="directorySearch" :prefix-icon="Search" clearable placeholder="名称 / 曾用名 / 信用代码" aria-label="搜索主体" />
        <el-segmented v-model="scope" :options="directoryScopes" size="small" class="field-control" aria-label="主体类型" />
        <el-checkbox v-model="showArchived">含已停用</el-checkbox>
        <ul v-if="directory.length" class="registry-entity-list">
          <li v-for="entity in directory" :key="entity.id">
            <button type="button" class="registry-entity" :aria-pressed="entity.id===selectedId && !selectedRelationId"
              @click="selectNode(entity.id,true); if(narrow) openDetail()">
              <el-icon><OfficeBuilding v-if="entity.kind==='company'" /><User v-else /></el-icon>
              <span><strong>{{ entity.name }}</strong><small v-if="entity.archived || entity.credit_code">{{ entity.archived ? '已停用' : entity.credit_code }}</small></span>
            </button>
          </li>
        </ul>
        <p v-else class="muted">暂无匹配主体</p>
      </aside>

      <section class="panel stack registry-graph" aria-label="关系图谱" v-loading="historicBusy">
        <header class="panel-title">
          <h2>{{ graph.focus ? '主体关系图' : '公司关系总图' }}</h2>
          <div class="actions">
            <el-segmented v-model="viewStyle" :options="[{label:'图谱',value:'graph'},{label:'列表',value:'table'}]" aria-label="关系展示" size="small" />
            <el-button v-if="!asOf" size="small" :icon="Connection" @click="editRelation()">新增关系</el-button>
          </div>
        </header>
        <div class="actions graph-filters">
          <el-segmented v-model="layer" :options="layers" size="small" aria-label="关系图谱类型" />
          <el-date-picker v-model="asOf" type="date" value-format="YYYY-MM-DD" placeholder="按日期回看" aria-label="按日期回看" size="small" />
          <el-checkbox v-model="includeRelated">显示关联公司</el-checkbox>
        </div>
        <div v-if="graph.focus || asOf" class="actions registry-focus-row">
          <el-button v-if="graph.focus" size="small" @click="focusId=undefined; depth=1">返回总图</el-button>
          <el-button v-if="graph.focus && graph.hasMore" size="small" @click="depth++">展开下一层</el-button>
          <el-button v-if="graph.focus && depth>1" size="small" @click="depth=1">仅看直接关系</el-button>
          <el-tag v-if="asOf" type="info" size="small">回看 {{ asOf }}</el-tag>
          <el-button v-if="asOf" link type="primary" @click="asOf=undefined">返回当前</el-button>
        </div>
        <template v-if="viewStyle==='graph'">
          <RegistryGraph :nodes="graph.nodes" :edges="graph.edges" :focus="graph.focus" :selected="selectedId" :selected-edge="selectedRelationId"
            @node="selectNode" @edge="selectEdge" />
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

      <aside class="panel stack registry-preview" aria-label="图谱详情">
        <RegistryRelationDetails v-if="selectedEdge" :relation="selectedEdge" :entities="entities" :readonly="Boolean(asOf)"
          @select="selectNode" @edit="editRelation(selectedEdge)" @archive="editRelation(selectedEdge,!selectedEdge.archived)" />
        <template v-else-if="selected">
          <header><h2>{{ selected.name }}</h2><p class="muted">{{ entityLabel(selected) }}{{ selected.archived ? ' · 已停用' : '' }}</p>
            <p v-if="selected.name_from_current" class="muted">按当前档案名称定位</p></header>
          <dl v-if="selected.kind==='company'" class="registry-summary">
            <dt class="registry-code">信用代码</dt><dd class="registry-code">{{ selected.credit_code || '—' }}</dd>
            <dt>登记状态</dt><dd>{{ selected.status || '—' }}</dd>
            <dt>法定代表人</dt><dd>{{ legalRepresentatives.map(person=>person.name).join('、') || '—' }}</dd>
          </dl>
          <div class="actions"><el-button type="primary" size="small" @click="openDetail()">查看档案</el-button>
            <el-button v-if="!selected.archived && focusId!==selected.id" size="small" @click="focusId=selected.id; depth=1">聚焦主体</el-button></div>
        </template>
        <template v-else><h2>图谱详情</h2><p class="muted">选择主体或关系查看详情。</p></template>
      </aside>
    </div>

    <el-drawer v-model="detailOpen" :title="selected?.name || '主体档案'" size="min(100%, 940px)" append-to-body>
      <div v-if="selected" class="stack registry-profile">
        <div class="panel-title">
          <div class="actions"><el-tag size="small" :type="selected.archived ? 'info' : 'primary'">{{ selected.archived ? '已停用' : entityLabel(selected) }}</el-tag>
            <el-tag v-if="asOf" size="small" type="info">回看 {{ asOf }}</el-tag>
            <span v-if="selected.name_from_current" class="muted">按当前档案名称定位</span></div>
          <div v-if="!asOf" class="actions">
            <el-button v-if="selected.kind==='company'" size="small" @click="useTianyan(selected)">天眼查资料</el-button>
            <el-button v-if="!selected.archived" size="small" type="primary" @click="editEntity(selected.kind,selected)">编辑档案</el-button>
            <el-button size="small" :type="selected.archived ? 'primary' : 'danger'" plain
              @click="editEntity(selected.kind,selected,!selected.archived)">{{ selected.archived ? '恢复档案' : '停用档案' }}</el-button>
          </div>
        </div>
        <el-alert v-if="detailError" type="error" :title="detailError" :closable="false" show-icon>
          <el-button size="small" @click="auxKey++">重试</el-button>
        </el-alert>
        <el-tabs v-model="detailTab">
          <el-tab-pane name="information" :label="selected.kind==='company' ? '工商信息' : '人员信息'">
            <dl class="registry-information">
              <div><dt>{{ selected.kind==='company' ? '公司名称' : '姓名' }}</dt><dd>{{ selected.name }}</dd></div>
              <div><dt>{{ selected.kind==='company' ? '曾用名' : '别名' }}</dt><dd>{{ selected.aliases?.join('、') || '—' }}</dd></div>
              <template v-if="selected.kind==='company'">
                <div><dt>法定代表人</dt><dd>{{ legalRepresentatives.map(person=>person.name).join('、') || '—' }}</dd></div>
                <div v-for="field in companyFields" :key="field.key" :class="{'information-wide':'wide' in field}">
                  <dt>{{ field.label }}</dt><dd>{{ selected[field.key] || '—' }}</dd>
                </div>
              </template>
              <div v-for="(text,key) in selected.custom_fields" :key="key"><dt>{{ key }}</dt><dd>{{ text || '—' }}</dd></div>
              <div v-if="selected.note" class="information-wide"><dt>备注</dt><dd>{{ selected.note }}</dd></div>
            </dl>
          </el-tab-pane>
          <el-tab-pane name="relations" :label="selected.kind==='company' ? '股东、人员与业务关系' : '持股与任职'">
            <div class="stack">
              <div class="actions"><el-button v-if="!asOf && !selected.archived" size="small" type="primary" :icon="Plus" @click="editRelation()">新增关系</el-button>
                <el-checkbox v-model="showRelationsArchived">含已停用关系</el-checkbox></div>
              <el-table :data="entityRelations" empty-text="暂无登记关系" size="small">
                <el-table-column label="关联方" min-width="145"><template #default="{row}">
                  <el-button v-if="counterpart(row as RegistryRelation)" link type="primary"
                    @click="selectNode(counterpart(row as RegistryRelation)!.id); openDetail('relations')">{{ counterpart(row as RegistryRelation)?.name }}</el-button>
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
          <el-tab-pane v-if="selected.kind==='company' && !asOf" name="projects" label="关联项目">
            <div class="stack" v-loading="detailLoading">
              <div v-if="!selected.archived"><el-button :icon="Plus" size="small" @click="editRelation(undefined,undefined,'partner')">登记业务关系并关联项目</el-button></div>
              <el-table :data="companyProjects" empty-text="暂无关联项目" size="small">
                <el-table-column label="对方单位" prop="company" min-width="130" />
                <el-table-column label="项目名称" min-width="150"><template #default="{row}"><a :href="projectHref(row.id,'overview')">{{ row.title }}</a></template></el-table-column>
                <el-table-column label="项目编号" prop="project_number" min-width="100" />
                <el-table-column label="关联方式" prop="role" min-width="100" />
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
      </div>
    </el-drawer>
    <el-drawer v-model="edgeOpen" title="关系详情" size="min(100%, 480px)" append-to-body>
      <RegistryRelationDetails v-if="selectedEdge" :relation="selectedEdge" :entities="entities" :readonly="Boolean(asOf)"
        @select="selectNode" @edit="editRelation(selectedEdge)" @archive="editRelation(selectedEdge,!selectedEdge.archived)" />
    </el-drawer>
    <RegistryEntityEditor v-model="editorOpen" :kind="editor.kind" :entity="editor.entity" :seed="editor.seed"
      :source="editor.source" :source-note="editor.sourceNote" :archive="editor.archive" :evidence="evidencePending ? [] : editorEvidence" @saved="saveEntity" />
    <RegistryRelationEditor v-model="relationOpen" :relation="relationEditor.relation" :initial-entity="relationEditor.initialEntity"
      :initial-type="relationEditor.initialType" :archive="relationEditor.archive" :entities="live.entities"
      :evidence-by-entity="evidenceByEntity" @saved="saveRelation" @participants="ensureEvidence" />
    <RegistryTianyan v-model="tianyanOpen" :entity="tianyanEntity" @use="useReference" />
  </article>
</template>

<style scoped>
.registry-workspace { display:grid; grid-template-columns:minmax(175px,.73fr) minmax(0,2.8fr) minmax(175px,.85fr);
  gap:12px; align-items:start; }
.registry-workspace > .panel { padding:13px; }
.registry-directory, .registry-graph { gap:10px; }
.registry-workspace h2 { font-size:1rem; margin:0; }
.registry-workspace p { margin:4px 0 0; }
.registry-entity-list { list-style:none; padding:0; margin:0; max-height:490px; overflow:auto; }
.registry-entity { display:flex; align-items:center; gap:8px; width:100%; min-height:41px; padding:7px 8px;
  background:transparent; color:var(--ink); border:1px solid transparent; border-radius:7px; cursor:pointer;
  text-align:left; font:inherit; }
.registry-entity:hover { background:var(--table-head); }
.registry-entity[aria-pressed="true"] { background:var(--table-head); color:var(--brand); border-color:var(--stroke); }
.registry-entity span { overflow-wrap:anywhere; min-width:0; }
.registry-entity .el-icon { color:var(--brand); flex:none; }
.registry-entity strong { font-weight:650; }
.registry-entity small { display:block; color:var(--subtle); font-size:12px; }
.registry-directory :deep(.el-segmented__item) { padding-inline:5px; }
.graph-filters :deep(.el-date-editor) { width:140px; }
.graph-filters .el-checkbox { margin-right:0; }
.registry-focus-row .el-button, .registry-actions .el-button, .registry-profile .el-button { margin-left:0; }
.registry-preview h2 { overflow-wrap:anywhere; }
.registry-directory-trigger { display:none; }
.registry-legend { display:flex; flex-wrap:wrap; gap:5px 12px; font-size:.84rem; color:var(--subtle); }
.registry-legend span { display:inline-flex; align-items:center; gap:5px; }
.registry-legend span::before { content:''; width:14px; height:2px; background:currentColor; }
.registry-legend .equity { color:#12685c; }
.registry-legend .people { color:#5a42b1; }
.registry-legend .business { color:#945716; }
.registry-summary { display:grid; grid-template-columns:76px minmax(0,1fr); gap:8px; margin:0; font-size:.86rem; }
.registry-summary dt, .registry-information dt { color:var(--subtle); font-weight:650; }
.registry-summary dd, .registry-information dd { overflow-wrap:anywhere; margin:0; white-space:pre-wrap; }
.registry-summary .registry-code { grid-column:1/-1; }
.registry-summary dd.registry-code { margin-top:-6px; font-variant-numeric:tabular-nums; }
.registry-information { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); margin:0; gap:0 18px; }
.registry-information > div { display:grid; grid-template-columns:minmax(98px,33%) minmax(0,1fr); gap:10px;
  padding:9px 0; border-bottom:1px solid var(--stroke); }
.registry-information .information-wide { grid-column:1/-1; grid-template-columns:110px minmax(0,1fr); }
@media(max-width:1160px) {
  .registry-workspace { grid-template-columns:minmax(168px,.7fr) minmax(0,2fr); }
  .registry-preview { display:none; }
}
@media(max-width:670px) {
  .registry-workspace { grid-template-columns:minmax(0,1fr); }
  .registry-directory { display:none; }
  .registry-directory.on-mobile { display:flex; }
  .registry-directory-trigger { display:inline-flex; }
  .registry-entity-list { max-height:216px; }
  .registry-information { grid-template-columns:minmax(0,1fr); }
  .registry-information .information-wide { grid-template-columns:minmax(98px,33%) minmax(0,1fr); }
}
</style>
