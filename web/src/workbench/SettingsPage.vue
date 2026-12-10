<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { EditPen, FolderOpened, Plus } from '@element-plus/icons-vue';
import { api, loadSettings, messageOf, settings } from './client';
import StageEditor from './StageEditor.vue';
import StageTag from './StageTag.vue';
import { kinds, labels, type Page, type Stage } from './types';

const tab = ref('workspace');
const workspace = ref('');
const subject = ref('');
const backupDir = ref('');
const backupTime = ref('');
const keep = ref(30);
const archive = ref('');
const destination = ref('');
const navigation = ref<Page[]>([]);
const restoring = ref(false);
const stages = ref(false);
const stageTemplate = ref<Stage[]>([]);
const stageLoading = ref(false);
const stageError = ref('');
const stageRevision = ref(0);
const busy = ref('');
const error = ref('');
const success = ref('');

function sync() {
  const current = settings.value;
  if (!current) return;
  workspace.value = current.workspace ?? '';
  backupDir.value = current.backup_dir;
  backupTime.value = current.backup_time;
  keep.value = current.backup_keep;
  navigation.value = [...(current.navigation_order?.length
    ? current.navigation_order : ['todos', 'projects', ...kinds, 'accounts', 'registry'] as Page[])];
}
watch(() => Boolean(settings.value), ready => { if (ready) sync(); }, {immediate:true});
watch(tab, () => { error.value = ''; success.value = ''; });
watch([tab,stageRevision], async ([page], _old, onCleanup) => {
  if (page !== 'stages') return;
  const controller = new AbortController();
  onCleanup(() => controller.abort());
  stageLoading.value = true;
  stageError.value = '';
  try {
    const items = await api<Stage[]>('/projects/stage-template', {signal:controller.signal});
    if (!controller.signal.aborted) stageTemplate.value = items;
  } catch (reason) {
    if (!controller.signal.aborted) stageError.value = messageOf(reason);
  } finally {
    if (!controller.signal.aborted) stageLoading.value = false;
  }
});
const backupDirty = computed(() => backupDir.value.trim() !== settings.value?.backup_dir
  || backupTime.value !== settings.value?.backup_time || keep.value !== settings.value?.backup_keep);
const navigationDirty = computed(() => navigation.value.join() !== settings.value?.navigation_order?.join());

async function action(label: string, run: () => Promise<void>) {
  if (busy.value) return;
  error.value = '';
  success.value = '';
  busy.value = label;
  try { await run(); }
  catch (reason) { error.value = messageOf(reason); }
  finally { busy.value = ''; }
}
function pick(set: (path: string) => void) {
  void action('选择目录', async () => {
    const result = await api<{path: string | null}>('/pick-directory', {data:{}});
    if (result.path) set(result.path);
  });
}
function saveWorkspace() {
  void action('保存工作目录', async () => {
    await api('/settings', {method:'PUT', data:{workspace:workspace.value.trim()}});
    await loadSettings();
    workspace.value = settings.value?.workspace ?? '';
    success.value = '工作目录已保存。';
  });
}
function addSubject() {
  if (!subject.value.trim()) return;
  void action('新增主体', async () => {
    await api('/settings/subjects', {data:{name:subject.value.trim()}});
    await loadSettings();
    subject.value = '';
    success.value = '主体已添加。';
  });
}
function saveBackup() {
  void action('保存备份设置', async () => {
    await api('/settings', {method:'PUT', data:{
      backup_dir: backupDir.value.trim(), backup_time: backupTime.value, backup_keep: keep.value,
    }});
    await loadSettings();
    backupDir.value = settings.value?.backup_dir ?? '';
    backupTime.value = settings.value?.backup_time ?? '';
    keep.value = settings.value?.backup_keep ?? 30;
    success.value = '备份设置已保存。';
  });
}
function runBackup() {
  void action('立即备份', async () => {
    try {
      const result = await api<{archive: string}>('/backup', {data:{}});
      archive.value = result.archive;
      success.value = '备份已完成。备份包位置 ' + result.archive;
    } finally { await loadSettings(); }
  });
}
function restoreBackup() {
  void action('从备份恢复', async () => {
    const result = await api<{destination: string; state_dir: string}>('/restore', {
      data:{archive:archive.value.trim(), destination:destination.value.trim()},
    });
    success.value = '恢复到 ' + result.destination + '。关闭旧实例后，用启动参数 --state-dir 指定 ' + result.state_dir + ' 打开恢复后的工作台。';
  });
}
function move(index: number, offset: number) {
  const target = index + offset;
  if (target < 0 || target >= navigation.value.length) return;
  const [item] = navigation.value.splice(index, 1);
  navigation.value.splice(target, 0, item);
}
function saveNavigation() {
  void action('保存导航顺序', async () => {
    await api('/settings/navigation', {method:'PUT', data:{navigation_order:navigation.value}});
    await loadSettings();
    success.value = '导航顺序已保存。';
  });
}
</script>

<template>
  <section class="panel stack" aria-label="工作台设置" v-loading="!settings">
    <el-alert v-if="error" type="error" :title="error" :closable="false" show-icon />
    <el-alert v-if="success" type="success" :title="success" :closable="false" show-icon />
    <p v-if="busy" role="status" class="muted">{{ busy }}中…</p>
    <el-tabs v-model="tab" class="settings-tabs">
      <el-tab-pane name="workspace" label="工作目录">
        <el-form label-position="top" @submit.prevent="saveWorkspace">
          <el-form-item label="本机工作目录">
            <div class="settings-path">
              <el-input v-model="workspace" placeholder="输入本机绝对路径" aria-label="本机工作目录" :disabled="!!busy" />
              <el-button :icon="FolderOpened" :disabled="!!busy" @click="pick(path => workspace = path)">选择目录</el-button>
            </div>
          </el-form-item>
          <div class="actions">
            <el-button type="primary" native-type="submit" :disabled="!!busy || !workspace.trim()">保存工作目录</el-button>
            <span class="muted">原件按合同审核、档案库、法务催款和诉讼仲裁分别存放。</span>
          </div>
        </el-form>
      </el-tab-pane>

      <el-tab-pane name="subjects" label="项目主体">
        <el-form label-position="top" @submit.prevent="addSubject">
          <el-form-item label="项目主体名称">
            <div class="settings-path">
              <el-input v-model="subject" maxlength="80" placeholder="输入项目主体名称" aria-label="项目主体名称" :disabled="!!busy" />
              <el-button type="primary" :icon="Plus" native-type="submit" :disabled="!!busy || !subject.trim()">新增项目主体</el-button>
            </div>
          </el-form-item>
        </el-form>
        <div v-if="settings?.subjects.length" class="actions">
          <el-tag v-for="name in settings.subjects" :key="name" type="info">{{ name }}</el-tag>
        </div>
        <p v-else class="muted">暂无项目主体。</p>
      </el-tab-pane>

      <el-tab-pane name="backup" label="备份与恢复">
        <div class="stack">
          <el-form label-position="top" @submit.prevent="saveBackup">
            <el-form-item label="备份保存目录">
              <div class="settings-path">
                <el-input v-model="backupDir" placeholder="输入本机绝对路径" aria-label="备份保存目录" :disabled="!!busy" />
                <el-button :disabled="!!busy" @click="pick(path => backupDir = path)">选择目录</el-button>
              </div>
            </el-form-item>
            <div class="form-grid">
              <el-form-item label="每日备份时间">
                <el-input v-model="backupTime" type="time" aria-label="每日备份时间" :disabled="!!busy" />
              </el-form-item>
              <el-form-item label="保留备份数量">
                <el-input-number v-model="keep" :min="1" :step="1" controls-position="right"
                  aria-label="保留备份数量" :disabled="!!busy" />
              </el-form-item>
            </div>
            <el-button type="primary" native-type="submit" :disabled="!!busy || !backupDir.trim() || !backupTime || !Number.isInteger(keep)">
              保存备份设置
            </el-button>
          </el-form>
          <div class="actions">
            <span class="muted">最近成功备份 {{ settings?.last_backup || '暂无' }}</span>
            <el-button :disabled="!!busy || backupDirty" @click="runBackup">立即备份</el-button>
          </div>
          <p v-if="backupDirty" class="muted">请先保存备份设置再执行手动备份。</p>
          <el-alert v-if="settings?.backup_error" type="warning" :title="settings.backup_error" :closable="false" show-icon />
          <div><el-button :aria-expanded="restoring" :disabled="!!busy" @click="restoring = !restoring">从备份恢复</el-button></div>
          <el-form v-if="restoring" label-position="top" @submit.prevent="restoreBackup">
            <el-form-item label="备份包的完整路径">
              <el-input v-model="archive" placeholder="输入本机 ZIP 文件路径" aria-label="备份包的完整路径" :disabled="!!busy" />
            </el-form-item>
            <el-form-item label="恢复到空目录">
              <div class="settings-path">
                <el-input v-model="destination" placeholder="输入本机绝对路径" aria-label="恢复到空目录" :disabled="!!busy" />
                <el-button :disabled="!!busy" @click="pick(path => destination = path)">选择目录</el-button>
              </div>
            </el-form-item>
            <el-button type="primary" native-type="submit" :disabled="!!busy || !archive.trim() || !destination.trim()">
              恢复到此目录
            </el-button>
          </el-form>
        </div>
      </el-tab-pane>

      <el-tab-pane name="stages" label="生命周期">
        <section class="stack">
          <div class="panel-title"><h2>默认生命周期模板</h2>
            <el-button type="primary" :icon="EditPen" @click="stages = true">编辑默认阶段模板</el-button>
          </div>
          <el-alert v-if="stageError" :title="stageError" type="error" :closable="false" show-icon />
          <div v-if="stageError"><el-button size="small" @click="stageRevision++">重新读取</el-button></div>
          <el-skeleton v-else-if="stageLoading && !stageTemplate.length" :rows="3" animated />
          <ol v-else class="line-list settings-stages" aria-label="默认项目阶段" v-loading="stageLoading">
            <li v-for="stage in stageTemplate" :key="stage.id"><StageTag :stage="stage" /><span v-if="stage.color" class="file-path">{{ stage.color }}</span></li>
          </ol>
        </section>
      </el-tab-pane>

      <el-tab-pane name="navigation" label="导航顺序">
        <ol class="settings-nav">
          <li v-for="(item, index) in navigation" :key="item">
            <span>{{ labels[item] }}</span>
            <div class="actions">
              <el-button link :aria-label="'上移' + labels[item]" :disabled="index === 0 || !!busy" @click="move(index,-1)">上移</el-button>
              <el-button link :aria-label="'下移' + labels[item]" :disabled="index === navigation.length - 1 || !!busy" @click="move(index,1)">下移</el-button>
            </div>
          </li>
        </ol>
        <el-button type="primary" :disabled="!!busy || !navigationDirty" @click="saveNavigation">保存导航顺序</el-button>
      </el-tab-pane>
    </el-tabs>
    <StageEditor v-model="stages" @saved="stageRevision++" />
  </section>
</template>

<style scoped>
.settings-tabs { min-width: 0; --el-tabs-header-height: 42px; }
.settings-path { display: flex; gap: 8px; width: 100%; min-width: 0; }
.settings-path .el-input { min-width: 0; }
.settings-path .el-button { flex: none; }
.settings-nav { max-width: 560px; margin: 0 0 14px; padding: 0; list-style: none; }
.settings-nav li { display: flex; justify-content: space-between; align-items:center; gap: 8px; padding: 9px 0; border-bottom: 1px solid var(--stroke); }
.settings-stages { max-width: 630px; }
</style>
