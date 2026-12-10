<script setup lang="ts">
import { computed, defineAsyncComponent, onBeforeUnmount, onMounted, ref } from 'vue';
import zhCn from 'element-plus/es/locale/lang/zh-cn';
import { ArrowRight, Collection, Document, Files, FolderOpened, Menu, Memo, Money, OfficeBuilding, Setting, Suitcase, Tickets, User } from '@element-plus/icons-vue';
import { changed, loadSettings, messageOf, refreshProjects, settings } from './client';
import { isRegistryTab } from './registry';
import { kinds, labels, type Kind, type Page, type Tab } from './types';
import AccountsPage from './AccountsPage.vue';
import LegacyScreen from './LegacyScreen.vue';
import ListScreen from './ListScreen.vue';
import ProjectScreen from './ProjectScreen.vue';
import SettingsPage from './SettingsPage.vue';
import TodoScreen from './TodoScreen.vue';

const RegistryPage = defineAsyncComponent(() => import('./RegistryPage.vue'));
const defaultPages:Page[] = ['todos','projects',...kinds,'accounts','registry'];
const menuIcons = {todos:Tickets,projects:FolderOpened,contract:Document,archive:Files,collection:Money,litigation:Suitcase,accounts:User,registry:OfficeBuilding,settings:Setting};
const nav = computed(() => [...new Set([...(settings.value?.navigation_order.filter(item => defaultPages.includes(item)) ?? []),...defaultPages])]);
const hash = ref(location.hash.slice(1));
const initial = ref(true);
const error = ref('');
const mobileOpen = ref(false);
function identifier(value?:string|null) {
  const number = Number(value);
  return Number.isSafeInteger(number) && number > 0 ? number : undefined;
}
function isKind(value?:string): value is Kind { return kinds.some(kind => kind === value); }
function isPage(value?:string|null): value is Page { return Boolean(value && Object.hasOwn(labels,value)); }

const route = computed(() => {
  const [raw,search] = hash.value.split('?');
  const [head,id,tab] = raw.split('/');
  const query = new URLSearchParams(search);
  const page = isPage(head) ? head : 'todos';
  const from = query.get('from');
  const entityId=identifier(id);
  const registryTab=entityId ? from : id;
  return {page, id:entityId, tab:(isKind(tab) ? tab : 'overview') as Tab, from:isPage(from) ? from : 'projects' as Page,
    recordId:identifier(query.get('record')), projectId:identifier(query.get('project')), fileQuery:query.get('file') ?? undefined,
    action:query.get('action') ?? undefined, note:query.get('note') === '1', registrySection:tab, registryDate:query.get('as_of') || undefined,
    registryTab:isRegistryTab(registryTab) ? registryTab : undefined, registryFocus:identifier(query.get('focus'))};
});
const active = computed(() => route.value.page === 'projects' && route.value.id ? route.value.from : route.value.page);
const isList = computed(() => route.value.page === 'projects' || isKind(route.value.page));
function navigate() { hash.value=location.hash.slice(1); mobileOpen.value=false; }
async function initialize() {
  initial.value=true;
  error.value='';
  try { await loadSettings(); await refreshProjects(); }
  catch (reason) { error.value=messageOf(reason); }
  finally { initial.value=false; }
}
function reloadVisible() { if (document.visibilityState === 'visible' && settings.value) void changed().catch(() => undefined); }
onMounted(() => {
  window.addEventListener('hashchange',navigate);
  document.addEventListener('visibilitychange',reloadVisible);
  void initialize();
});
onBeforeUnmount(() => {
  window.removeEventListener('hashchange',navigate);
  document.removeEventListener('visibilitychange',reloadVisible);
});
</script>

<template>
  <el-config-provider :locale="zhCn">
  <div class="workbench-shell">
    <aside class="sidebar desktop-sidebar" aria-label="工作台导航">
      <a class="brand" href="#todos"><span class="brand-mark"><el-icon><Collection /></el-icon></span><span>法务工作台</span></a>
      <nav class="sidebar-menu">
        <a v-for="page in nav" :key="page" :href="`#${page}`" :aria-current="active === page ? 'page' : undefined">
          <el-icon><component :is="menuIcons[page]" /></el-icon><span>{{ labels[page] }}</span>
        </a>
      </nav>
      <div class="sidebar-foot">
        <a href="#settings" :aria-current="active === 'settings' ? 'page' : undefined"><el-icon><Setting /></el-icon>工作台设置</a>
      </div>
    </aside>
    <div class="workbench-main">
      <header class="topbar">
        <el-button class="mobile-menu-button" :icon="Menu" aria-label="打开导航" @click="mobileOpen=true" />
        <div class="topbar-location"><a href="#todos">工作台</a><el-icon><ArrowRight /></el-icon><span>{{ labels[active] }}</span></div>
        <el-button v-if="active !== 'todos'" tag="a" class="topbar-note" href="#todos?note=1" size="small" :icon="Memo">记一条</el-button>
      </header>
      <main class="main-content" id="workbench-main" v-loading="initial">
        <section v-if="error" class="page stack"><el-alert :title="error" type="error" :closable="false" show-icon /><div><el-button @click="initialize">重试</el-button></div></section>
        <template v-else-if="settings && !initial">
          <ProjectScreen v-if="route.page === 'projects' && route.id" :key="route.id" :id="route.id" :tab="route.tab" :from="route.from"
            :record-id="route.recordId" :action="route.action" :file-query="route.fileQuery" />
          <LegacyScreen v-else-if="isKind(route.page) && route.id" :key="`${route.page}-${route.id}`" :kind="route.page" :id="route.id" />
          <ListScreen v-else-if="isList" :key="route.page" :page="route.page as 'projects' | Kind" />
          <article v-else-if="route.page === 'accounts'" class="page"><header class="page-heading"><h1>工作账号</h1></header><AccountsPage /></article>
          <RegistryPage v-else-if="route.page === 'registry'" :entity-id="route.id" :section="route.registrySection" :tab="route.registryTab"
            :as-of="route.registryDate" :focus-id="route.registryFocus" />
          <article v-else-if="route.page === 'settings'" class="page"><header class="page-heading"><h1>工作台设置</h1></header><SettingsPage /></article>
          <TodoScreen v-else :project-id="route.projectId" :record-id="route.recordId" :jump-to-notes="route.note" />
        </template>
      </main>
    </div>
    <el-drawer v-model="mobileOpen" direction="ltr" title="法务工作台" size="min(82vw, 260px)" class="mobile-nav">
      <nav class="sidebar-menu" aria-label="移动导航">
        <a v-for="page in [...nav,'settings' as const]" :key="page" :href="`#${page}`" :aria-current="active === page ? 'page' : undefined" @click="mobileOpen=false">
          <el-icon><component :is="menuIcons[page]" /></el-icon><span>{{ labels[page] }}</span>
        </a>
      </nav>
    </el-drawer>
  </div>
  </el-config-provider>
</template>
