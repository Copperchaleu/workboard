<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, useId, watch } from 'vue';
import { Aim, Minus, Plus } from '@element-plus/icons-vue';
import { ElButtonGroup } from 'element-plus';
import { entityLabel, relationLabel, relations, type RegistryEntity, type RegistryRelation } from './registry';

const props = defineProps<{ nodes:RegistryEntity[]; edges:RegistryRelation[]; focus?:number;
  selected?:number; selectedEdge?:number }>();
const emit = defineEmits<{node:[id:number]; edge:[id:number]}>();
const viewport = ref<HTMLElement>();
const scale = ref(1);
const identifiers = useId();
const nodeWidth = 166;
const nodeHeight = 58;
const columnStep = 272;
const rowStep = 155;
type Position = {x:number; y:number};

const layout = computed(() => {
  const positions = new Map<number,Position>();
  const nodes = props.nodes;
  const anchor = props.focus === undefined ? undefined : nodes.find(node => node.id === props.focus);
  if (!anchor) {
    const columns = Math.min(5, Math.max(2, Math.ceil(Math.sqrt(nodes.length * 1.35))));
    const width = Math.max(610, (columns - 1) * columnStep + nodeWidth + 56);
    const rowCount = Math.max(1, Math.ceil(nodes.length / columns));
    const height = Math.max(310, rowCount * rowStep + 50);
    nodes.forEach((node,index) => {
      const first = Math.floor(index / columns) * columns;
      const rowSize = Math.min(columns, nodes.length - first);
      positions.set(node.id,{x:width/2 + (index - first - (rowSize - 1)/2) * columnStep,
        y:height/2 + (Math.floor(index / columns) - (rowCount - 1)/2) * rowStep});
    });
    return {width,height,positions};
  }

  const neighbors = new Map<number,number[]>();
  for (const link of props.edges) {
    if (!neighbors.has(link.from_id)) neighbors.set(link.from_id, []);
    if (!neighbors.has(link.to_id)) neighbors.set(link.to_id, []);
    neighbors.get(link.from_id)?.push(link.to_id);
    neighbors.get(link.to_id)?.push(link.from_id);
  }
  const rings: number[][] = [[anchor.id]];
  const seen = new Set([anchor.id]);
  for (const ring of rings) {
    const next = ring.flatMap(id => neighbors.get(id) ?? []).filter(id => {
      if (seen.has(id)) return false;
      seen.add(id);
      return true;
    });
    if (next.length) rings.push(next);
  }
  let radius = 0;
  for (const [index,ring] of rings.entries()) {
    if (!index) {
      positions.set(anchor.id,{x:0,y:0});
      continue;
    }
    radius = Math.max(radius + 175, ring.length * 236 / (2 * Math.PI), 270);
    ring.forEach((id,offset) => {
      const angle = Math.PI + (offset + (index % 2 === 0 ? .5 : 0)) * 2 * Math.PI / ring.length;
      positions.set(id,{x:Math.cos(angle) * radius,y:Math.sin(angle) * radius * .72});
    });
  }
  const width = Math.max(610, 2 * radius + nodeWidth + 36);
  const height = Math.max(310, 1.44 * radius + nodeHeight + 58);
  for (const [id,pos] of positions) positions.set(id,{x:pos.x + width/2,y:pos.y + height/2});
  return {width,height,positions};
});

const lines = computed(() => {
  const groups = new Map<string,RegistryRelation[]>();
  for (const edge of props.edges) {
    const key = [edge.from_id,edge.to_id].sort((a,b) => a-b).join('-');
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key)?.push(edge);
  }
  return Array.from(groups.values()).flatMap(group => group.flatMap((edge,index) => {
    const start = layout.value.positions.get(edge.from_id);
    const end = layout.value.positions.get(edge.to_id);
    if (!start || !end) return [];
    const dx = end.x - start.x;
    const dy = end.y - start.y;
    const length = Math.hypot(dx,dy);
    if (length < 1) return [];
    const boundary = 1 / Math.max(Math.abs(dx)/(nodeWidth/2 + 3),Math.abs(dy)/(nodeHeight/2 + 3));
    const a = {x:start.x + dx*boundary,y:start.y + dy*boundary};
    const b = {x:end.x - dx*boundary,y:end.y - dy*boundary};
    const direction = edge.from_id < edge.to_id ? 1 : -1;
    const offset = direction * (index - (group.length - 1)/2) * 34;
    const middle = {x:(a.x+b.x)/2 - dy/length*offset,y:(a.y+b.y)/2 + dx/length*offset};
    return [{edge,group:relations[edge.type].group,x:middle.x,y:middle.y,
      path:['M',a.x,a.y,'Q',2*middle.x-(a.x+b.x)/2,2*middle.y-(a.y+b.y)/2,b.x,b.y].join(' ')}];
  }));
});

function fit() {
  const view = viewport.value;
  if (!view) return;
  scale.value = Math.max(.72, Math.min(1, (view.clientWidth - 14) / layout.value.width));
  nextTick(() => {
    view.scrollLeft = Math.max(0, (view.scrollWidth - view.clientWidth) / 2);
    view.scrollTop = Math.max(0, (view.scrollHeight - view.clientHeight) / 2);
  });
}
function zoom(amount:number) {
  const view = viewport.value;
  if (!view) return;
  const nextScale = Math.max(.64,Math.min(1.7,scale.value + amount));
  const centerX = (view.scrollLeft + view.clientWidth/2) / scale.value;
  const centerY = (view.scrollTop + view.clientHeight/2) / scale.value;
  scale.value = nextScale;
  nextTick(() => {
    view.scrollLeft = Math.max(0, centerX * nextScale - view.clientWidth/2);
    view.scrollTop = Math.max(0, centerY * nextScale - view.clientHeight/2);
  });
}
let drag: {id:number; x:number; y:number; left:number; top:number} | undefined;
function panStart(event:PointerEvent) {
  const view = viewport.value;
  if (!view || event.pointerType !== 'mouse' || event.button !== 0 || (event.target as HTMLElement).closest('button')) return;
  drag = {id:event.pointerId,x:event.clientX,y:event.clientY,left:view.scrollLeft,top:view.scrollTop};
  view.setPointerCapture(event.pointerId);
}
function pan(event:PointerEvent) {
  const view = viewport.value;
  if (view && drag?.id === event.pointerId) {
    view.scrollLeft = drag.left + drag.x - event.clientX;
    view.scrollTop = drag.top + drag.y - event.clientY;
  }
}
function panEnd() { drag = undefined; }
let resize:ResizeObserver | undefined;
onMounted(() => {
  fit();
  if (viewport.value && typeof ResizeObserver !== 'undefined') {
    resize = new ResizeObserver(fit);
    resize.observe(viewport.value);
  }
});
onUnmounted(() => resize?.disconnect());
watch(() => [layout.value.width,layout.value.height,props.focus], () => nextTick(fit));
</script>

<template>
  <div class="graph-frame">
    <div v-if="nodes.length" class="graph-tools" aria-label="图谱缩放">
      <el-button-group>
        <el-button size="small" :icon="Minus" aria-label="缩小图谱" @click="zoom(-.12)" />
        <el-button size="small" :icon="Aim" aria-label="适配图谱" @click="fit" />
        <el-button size="small" :icon="Plus" aria-label="放大图谱" @click="zoom(.12)" />
      </el-button-group>
    </div>
    <div ref="viewport" class="graph-viewport" aria-label="企业关系图谱" role="region"
      @pointerdown="panStart" @pointermove="pan" @pointerup="panEnd" @pointercancel="panEnd" @lostpointercapture="panEnd">
      <el-empty v-if="!nodes.length" description="当前范围内暂无主体" :image-size="72" />
      <div v-else class="graph-space" :style="{width:layout.width*scale+'px',height:layout.height*scale+'px'}">
        <div class="graph-layout" :style="{width:layout.width+'px',height:layout.height+'px',transform:'scale('+scale+')'}">
          <svg :width="layout.width" :height="layout.height" class="graph-lines" aria-hidden="true">
            <defs>
              <marker v-for="group in ['equity','people','business']" :id="identifiers+group" :key="group"
                markerWidth="9" markerHeight="8" refX="8" refY="4" orient="auto" markerUnits="userSpaceOnUse">
                <path d="M0 0 L8 4 L0 8 Z" :class="group" />
              </marker>
            </defs>
            <path v-for="line in lines" :key="line.edge.id" :class="[line.group, {active:line.edge.id===selectedEdge}]"
              :d="line.path" :marker-end="line.edge.type === 'partner' ? undefined : 'url(#'+identifiers+line.group+')'" />
          </svg>
          <button v-for="line in lines" :key="'link-'+line.edge.id" type="button" class="graph-edge"
            :class="[line.group,{selected:line.edge.id===selectedEdge}]" :style="{left:line.x+'px',top:line.y+'px'}"
            :title="relationLabel(line.edge)" :aria-pressed="line.edge.id===selectedEdge" @click="emit('edge',line.edge.id)">
            {{ relationLabel(line.edge) }}
          </button>
          <template v-for="node in nodes" :key="node.id">
            <button v-if="layout.positions.has(node.id)" type="button" class="graph-node"
              :class="{person:node.kind==='person',managed:node.managed,focused:node.id===focus}"
              :style="{left:layout.positions.get(node.id)?.x+'px',top:layout.positions.get(node.id)?.y+'px',
                width:nodeWidth+'px',minHeight:nodeHeight+'px'}"
              :aria-pressed="node.id===selected && !selectedEdge" :title="node.name+(node.name_from_current ? ' · 当前档案名称' : '')" @click="emit('node',node.id)">
              <span>{{ node.name }}</span><small>{{ entityLabel(node) }}</small>
            </button>
          </template>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.graph-frame { position:relative; min-width:0; border:1px solid var(--stroke); border-radius:10px; overflow:hidden; }
.graph-viewport { min-height:310px; max-height:564px; overflow:auto; overscroll-behavior:contain;
  background-color:var(--subsurface,#f4f8ff); background-image:radial-gradient(#bacbe0 1px,transparent 1px); background-size:19px 19px;
  cursor:grab; }
.graph-viewport:active { cursor:grabbing; }
.graph-tools { position:absolute; bottom:12px; right:12px; z-index:2; }
.graph-space { position:relative; margin-inline:auto; }
.graph-layout { position:absolute; transform-origin:top left; }
.graph-lines { position:absolute; inset:0; pointer-events:none; }
.equity { --relation:#12685c; --relation-tint:#e6f7f1; }
.people { --relation:#5a42b1; --relation-tint:#f0ebff; }
.business { --relation:#945716; --relation-tint:#fff2e0; }
.graph-lines > path { fill:none; stroke:var(--relation); stroke-width:1.45; opacity:.66; }
.graph-lines > path.active { stroke-width:3; opacity:1; }
.graph-lines marker path { fill:var(--relation); }
.graph-edge, .graph-node { position:absolute; transform:translate(-50%,-50%); font:inherit; cursor:pointer; }
.graph-edge { color:var(--relation); background:var(--relation-tint); border:1px solid var(--relation); border-radius:999px;
  max-width:130px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; padding:2px 7px; font-size:13px; font-weight:600; }
.graph-edge.selected { outline:2px solid var(--relation); outline-offset:2px; }
.graph-node { display:flex; flex-direction:column; justify-content:center; gap:4px; text-align:left; padding:8px 11px; border:1px solid #b4c3d4;
  border-radius:10px; color:var(--ink); background:var(--surface); box-shadow:0 3px 11px #204b7a20; }
.graph-node > span { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; max-width:100%; font-weight:650; }
.graph-node > small { color:var(--subtle); font-size:13px; }
.graph-node.managed { background:#eaf2ff; border-color:#83a3d7; }
.graph-node.person { background:#f5f0ff; border-color:#b8a8df; border-radius:18px; }
.graph-node[aria-pressed="true"], .graph-node.focused { outline:2px solid var(--brand); outline-offset:2px; }
@media (max-width:600px) { .graph-viewport { max-height:390px; } }
</style>
