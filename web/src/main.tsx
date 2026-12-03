import { useEffect, useRef, useState, type ComponentProps, type DragEvent } from 'react';
import { createRoot } from 'react-dom/client';
import Details from './Details';
import EntryForm from './EntryForm';
import MatterForm from './MatterForm';
import SettingsDialog, { type SettingsTab } from './SettingsDialog';
import TodoPage, { type TodoProject } from './TodoPage';
import { ChooseDestination, copyFiles, DeleteRecord, droppedFiles } from './RecordActions';
import {
  api,
  DateInput,
  Field,
  Icon,
  isMatter,
  Modal,
  msg,
  Notice,
  nouns,
  Status,
  types,
  type Entry,
  type IconName,
  type ID,
  type Kind,
  type Settings,
} from './shared';
import './styles.css';

const blank = {
  q: '',
  contract_type: '',
  progress: '',
  priority: '',
  company: '',
  subject: '',
  sales: '',
  date_from: '',
  date_to: '',
  amount_min: '',
  amount_max: '',
  no_amount: '',
  availability: '',
};
type Filters = typeof blank;
type Layer =
  | { mode: 'settings'; firstTab?: SettingsTab; thenCreate?: boolean }
  | { mode: 'form'; row?: Entry; returnToList?: boolean; managingSubjects?: boolean }
  | { mode: 'delete'; row: Entry }
  | { mode: 'destination'; files: File[] }
  | { mode: 'import'; launchHash: string; destination?: string }
  | null;
const sections: Kind[] = ['contract', 'archive', 'collection', 'litigation'];
function readId(value: string | null | undefined) {
  const number = Number(value);
  return /^[1-9]\d*$/.test(value ?? '') && Number.isSafeInteger(number) ? number : null;
}
function readRoute() {
  const [path, search] = window.location.hash.slice(1).split('?', 2);
  const [section, id, ...extra] = path.split('/');
  const registeredKind = sections.find(item => item === section);
  const kind = registeredKind ?? 'contract';
  const projectId = registeredKind && !extra.length ? readId(id) : null;
  const todoPage = path === 'todos';
  const todoQuery = new URLSearchParams(search);
  const todoProjectId = todoPage ? readId(todoQuery.get('project')) : null;
  const todoNotes = todoPage && todoProjectId === null && todoQuery.get('view') === 'notes';
  return { kind, projectId, todoPage, todoProjectId, todoNotes };
}
const projectHref = (kind: Kind, id: ID) => '#' + kind + '/' + id;
const descriptions: Record<Kind, string> = {
  contract: '登记合同审核事项，查阅项目文件与原件。',
  archive: '独立归档项目材料，检索并打开本机原件。',
  collection: '跟进应收款项，记录联络与回款。',
  litigation: '跟踪案件进展、机构联络和开庭安排。',
};
function ProjectForm(props: ComponentProps<typeof EntryForm>) {
  return isMatter(props.kind) ? <MatterForm {...props} kind={props.kind} /> : <EntryForm {...props} />;
}
function Mark() {
  return (
    <svg width="37" height="40" viewBox="0 0 37 40" aria-hidden="true" fill="none">
      <path d="M3.5 6.5 17.5 2.5l15 4v23l-15 7-14-7z" stroke="#E0CFA5" strokeWidth="1.65" />
      <path
        d="M9 12.3 17.6 10l9 2.3M9 17l8.6-2.4 9 2.4M9 21.8l8.6-2.4 9 2.4M17.6 19.4v10"
        stroke="#E0CFA5"
        strokeWidth="1.65"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}
function EmptyArt() {
  return (
    <svg
      className="empty-art"
      aria-hidden="true"
      width="142"
      height="85"
      viewBox="0 0 142 85"
      fill="none"
    >
      <ellipse cx="71" cy="73" rx="42" ry="5" fill="#E9EDE6" />
      <path
        d="M35 32a3 3 0 0 1 3-3h17l5 5h45a3 3 0 0 1 3 3v31H35z"
        fill="#C6D5CA"
        stroke="#66867A"
        strokeWidth="1.4"
      />
      <rect
        x="47"
        y="17"
        width="39"
        height="43"
        rx="2"
        transform="rotate(-8 47 17)"
        fill="#F5F0DF"
        stroke="#B4AE94"
        strokeWidth="1.4"
      />
      <path d="M61 14h28l9 9v37H61z" fill="#FBFBF6" stroke="#819D8D" strokeWidth="1.4" />
      <path d="M89 14v10h9M68 31h22M68 37h17" stroke="#B2C3B4" strokeWidth="1.4" />
      <path
        d="M35 40h74l-5 28a4 4 0 0 1-4 3H43a4 4 0 0 1-4-3z"
        fill="#DFE9DE"
        stroke="#66867A"
        strokeWidth="1.5"
      />
      <rect x="58" y="48" width="25" height="9" rx="2" fill="#F6F7EE" stroke="#91A596" />
      <path d="M64 52.5h13" stroke="#9BAA96" />
    </svg>
  );
}
function Metric({
  icon,
  label,
  value,
  tone,
}: {
  icon: IconName;
  label: string;
  value: number | null;
  tone: string;
}) {
  return (
    <div className={'metric ' + tone}>
      <span className="metric-icon">
        <Icon name={icon} size={21} />
      </span>
      <div>
        <div className="metric-label">{label}</div>
        <strong>{value === null ? '—' : value.toLocaleString('zh-CN')}</strong>
      </div>
    </div>
  );
}
function RecentCommunication({ communication }: { communication: Entry['latest_communication'] }) {
  if (!communication) return <span className="communication-empty">暂无沟通备注</span>;
  const { event_date: date, note } = communication;
  const excerpt = note.split('\n').slice(0, 2).join('\n').slice(0, 64).trimEnd();
  return (
    <>
      <time dateTime={date}>{date}</time>
      {excerpt === note ? (
        <p>{note}</p>
      ) : (
        <details>
          <summary>
            <span className="communication-excerpt">{excerpt}…</span>
            <span className="communication-expand">展开备注</span>
            <span className="communication-collapse">收起备注</span>
          </summary>
          <p>{note}</p>
        </details>
      )}
    </>
  );
}
function App() {
  const [{ kind, projectId, todoPage, todoProjectId, todoNotes }, setRoute] = useState(readRoute);
  const [menu, setMenu] = useState(false);
  const [settings, setSettings] = useState<Settings | null>(null);
  const [settingsError, setSettingsError] = useState('');
  const [settingsTick, setSettingsTick] = useState(0);
  const [byKind, setByKind] = useState<Record<Kind, Filters>>({
    contract: { ...blank }, archive: { ...blank }, collection: { ...blank }, litigation: { ...blank },
  });
  const matter = isMatter(kind);
  const collection = kind === 'collection';
  const [matterSort, setMatterSort] = useState({ collection: 'date', litigation: 'date' });
  const dateLabelForPage = matter ? '立项日期' : kind === 'archive' ? '合同生效日期' : '业务日期';
  const filters = byKind[kind];
  const [advanced, setAdvanced] = useState(false);
  const [all, setAll] = useState<Entry[]>([]);
  const [rows, setRows] = useState<Entry[]>([]);
  const [statsLoading, setStatsLoading] = useState(true);
  const [queryLoading, setQueryLoading] = useState(true);
  const [refreshIssue, setRefreshIssue] = useState('');
  const [error, setError] = useState('');
  const [statsError, setStatsError] = useState('');
  const [note, setNote] = useState('');
  const [tick, setTick] = useState(0);
  const [refreshing, setRefreshing] = useState(false);
  const [layer, setLayer] = useState<Layer>(null);
  const [page, setPage] = useState(1);
  const [draftFiles, setDraftFiles] = useState<File[]>([]);
  const [hoverRow, setHoverRow] = useState<string | null>(null);
  const [progress, setProgress] = useState('');
  const [importResult, setImportResult] = useState('');
  const [fileRevision, setFileRevision] = useState(0);
  const importing = useRef(false);
  const workspace = settings?.workspace;
  const subjects = settings?.subjects ?? [];
  const query = new URLSearchParams({ kind });
  for (const [key, val] of Object.entries(filters))
    if (val.trim() && key !== 'availability' && key !== 'subject') query.set(key, val.trim());
  if (filters.subject === 'unassigned') query.set('no_subject', '1');
  else if (filters.subject) query.set('subject', filters.subject.slice('name:'.length));
  const queryString = query.toString();
  const hasServerFilters = query.size > 1;
  const loading = hasServerFilters ? queryLoading : statsLoading;
  const badFilter =
    filters.date_from && filters.date_to && filters.date_from > filters.date_to
      ? '开始日期应早于或等于结束日期。'
      : filters.amount_min &&
          filters.amount_max &&
          Number(filters.amount_min) > Number(filters.amount_max)
        ? '最低金额应小于或等于最高金额。'
        : '';
  const hasFilters = Object.values(filters).some(Boolean);
  const extraCount = Object.entries(filters).filter(
    ([k, v]) => k !== 'q' && k !== 'contract_type' && v,
  ).length;
  useEffect(() => {
    const protect = (event: globalThis.DragEvent) => {
      if (event.dataTransfer && Array.from(event.dataTransfer.types).includes('Files')) event.preventDefault();
    };
    window.addEventListener('dragover', protect);
    window.addEventListener('drop', protect);
    return () => { window.removeEventListener('dragover', protect); window.removeEventListener('drop', protect); };
  }, []);
  useEffect(() => {
    const listener = () => {
      setRoute(readRoute());
      setMenu(false);
      setLayer(current => current?.mode === 'import' && importing.current ? current : null);
      setDraftFiles([]);
      setHoverRow(null);
      setNote('');
      setRefreshIssue('');
    };
    window.addEventListener('hashchange', listener);
    return () => window.removeEventListener('hashchange', listener);
  }, []);
  useEffect(() => {
    if (!todoNotes) window.scrollTo(0, 0);
  }, [kind, projectId, todoPage, todoProjectId, todoNotes]);
  useEffect(() => setAdvanced(false), [kind]);
  useEffect(() => {
    const controller = new AbortController();
    setSettingsError('');
    api<Settings>('/settings', { signal: controller.signal })
      .then((value) => {
        if (!controller.signal.aborted) setSettings(value);
      })
      .catch((err) => {
        if (!controller.signal.aborted) setSettingsError(msg(err));
      });
    return () => controller.abort();
  }, [settingsTick]);
  useEffect(() => {
    const controller = new AbortController();
    setStatsLoading(true);
    setStatsError('');
    if (!workspace || todoPage || projectId !== null) {
      setAll([]);
      setStatsLoading(false);
      return;
    }
    api<Entry[]>('/records?kind=' + kind, { signal: controller.signal })
      .then((data) => {
        if (!controller.signal.aborted) setAll(data);
      })
      .catch((err) => {
        if (!controller.signal.aborted) {
          setStatsError(msg(err));
          setAll([]);
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setStatsLoading(false);
      });
    return () => controller.abort();
  }, [kind, workspace, tick, projectId, todoPage]);
  useEffect(() => {
    const controller = new AbortController();
    setQueryLoading(true);
    setError('');
    if (!workspace || todoPage || projectId !== null || !hasServerFilters || badFilter) {
      setRows([]);
      setQueryLoading(false);
      return;
    }
    const timer = setTimeout(() => {
      api<Entry[]>('/records?' + queryString, { signal: controller.signal })
        .then((data) => {
          if (!controller.signal.aborted) setRows(data);
        })
        .catch((err) => {
          if (!controller.signal.aborted) {
            setError(msg(err));
            setRows([]);
          }
        })
        .finally(() => {
          if (!controller.signal.aborted) setQueryLoading(false);
        });
    }, 100);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [workspace, queryString, hasServerFilters, badFilter, tick, projectId, todoPage]);
  useEffect(() => {
    setPage(1);
  }, [filters, kind, workspace]);
  useEffect(() => {
    if (!note) return;
    const timer = setTimeout(() => setNote(''), 4500);
    return () => clearTimeout(timer);
  }, [note]);
  const change = (key: keyof Filters, value: string) =>
    setByKind((prev) => ({
      ...prev,
      [kind]: {
        ...prev[kind],
        [key]: value,
        ...(key === 'no_amount' && value ? { amount_min: '', amount_max: '' } : {}),
      },
    }));
  const reset = () => setByKind((prev) => ({ ...prev, [kind]: { ...blank } }));
  const newEntry = () => {
    setDraftFiles([]);
    setLayer(workspace ? { mode: 'form' } : { mode: 'settings', thenCreate: true });
  };
  function showProjectTodos(id: ID) {
    setLayer(null);
    window.location.hash = 'todos?project=' + encodeURIComponent(id);
  }
  function openTodoProject(project: TodoProject) {
    window.location.hash = projectHref(project.kind, project.id);
  }
  function finishImport({ launchHash, destination }: Extract<Layer, { mode: 'import' }>) {
    setLayer(null);
    if (destination && launchHash === window.location.hash) window.location.hash = destination;
  }
  async function importInto(id: ID, files: File[], destination?: string) {
    if (!files.length || !settings || importing.current) return;
    importing.current = true;
    setNote('');
    setImportResult('');
    setProgress('正在准备文件…');
    const importLayer = { mode: 'import' as const, destination, launchHash: window.location.hash };
    setLayer(importLayer);
    try {
      const result = await copyFiles(id, files, settings.token, setProgress);
      setTick(x => x + 1);
      if (result.count) setFileRevision(x => x + 1);
      setProgress('');
      if (result.failures.length || result.renamed.length) {
        setImportResult([`已存入 ${result.count} 个文件。`, ...result.renamed.map(s => '同名文件已另存：' + s), ...result.failures].join('\n'));
      } else {
        finishImport(importLayer);
        setNote(`已存入 ${result.count} 个文件。`);
      }
    } finally { importing.current = false; }
  }
  function targetRow(event: DragEvent) {
    return event.target instanceof Element ? event.target.closest('tr[data-record-id]')?.getAttribute('data-record-id') ?? null : null;
  }
  function drop(event: DragEvent) {
    if (!Array.from(event.dataTransfer.types).includes('Files')) return;
    event.preventDefault();
    setHoverRow(null);
    if (importing.current || !settings) return;
    const files = droppedFiles(event.dataTransfer);
    if (!files.length) { setNote('请拖入文件，可同时选择多个文件。'); return; }
    if (layer?.mode === 'form') {
      if (!layer.managingSubjects) setDraftFiles(items => [...items, ...files]);
      return;
    }
    if (layer?.mode === 'destination') { setLayer({mode: 'destination', files: [...layer.files, ...files]}); return; }
    if (layer || todoPage) return;
    if (projectId !== null) {
      const target = event.target instanceof Element
        ? event.target.closest<HTMLElement>('[data-project-drop]')
        : null;
      if (target?.dataset.projectDrop === kind) void importInto(projectId, files);
      return;
    }
    const row = targetRow(event);
    if (row) { void importInto(row, files); return; }
    if (workspace && (statsLoading || statsError || all.some(item => item.kind === kind))) {
      setLayer({ mode: 'destination', files });
    } else {
      setDraftFiles(files);
      setLayer(workspace ? { mode: 'form' } : { mode: 'settings', thenCreate: true });
    }
  }
  function openSettings(firstTab: SettingsTab = 'workspace') {
    setMenu(false);
    setLayer({ mode: 'settings', firstTab });
  }
  async function refreshIndex() {
    if (!settings || refreshing) return;
    setRefreshing(true);
    setRefreshIssue('');
    setNote('');
    try {
      const result = await api<{ count: number; errors?: unknown[] }>('/refresh', {
        data: { kind },
        token: settings.token,
      });
      setTick((x) => x + 1);
      if (result.errors?.length) {
        const reasons = result.errors.map((item) =>
          typeof item === 'string'
            ? item
            : item && typeof item === 'object' && 'error' in item
              ? String(item.error)
              : JSON.stringify(item),
        );
        setRefreshIssue('部分目录未刷新：' + reasons.join('；'));
      } else {
        setNote('文件索引已刷新。');
      }
    } catch (err) {
      setRefreshIssue(msg(err));
    } finally {
      setRefreshing(false);
    }
  }
  const visible = (hasServerFilters ? rows : all).filter(
    (row) => !filters.availability || row.available === (filters.availability === 'online'),
  );
  if (matter && matterSort[kind] === 'priority')
    visible.sort((a, b) => (a.priority || '').localeCompare(b.priority || ''));
  if (matter && matterSort[kind] === 'progress')
    visible.sort((a, b) => Number(a.progress) - Number(b.progress));
  const pageCount = Math.max(1, Math.ceil(visible.length / 12));
  const currentPage = Math.min(page, pageCount);
  const sliced = visible.slice((currentPage - 1) * 12, currentPage * 12);
  const labels = nouns[kind];
  const connectionState = settingsError ? <>
    <Notice>{settingsError}</Notice>
    <button className="btn" onClick={() => setSettingsTick(x => x + 1)}>重新连接</button>
  </> : <p className="loading" role="status">正在连接工作台…</p>;
  const metricsReady = !!settings && !statsLoading && !statsError;
  const dateLabel = new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric',
    month: 'long',
    day: 'numeric',
    weekday: 'long',
  }).format(new Date());
  return (
    <div className="app-shell" onDrop={drop} onDragOver={event => {
      if (Array.from(event.dataTransfer.types).includes('Files')) {
        event.preventDefault();
        event.dataTransfer.dropEffect = 'copy';
        setHoverRow(!layer ? targetRow(event) : null);
      }
    }} onDragLeave={event => {
      if (!(event.relatedTarget instanceof Node) || !event.currentTarget.contains(event.relatedTarget)) setHoverRow(null);
    }}>
      {menu && <button className="nav-scrim" aria-label="关闭导航" onClick={() => setMenu(false)} />}
      <aside className={'sidebar' + (menu ? ' expanded' : '')}>
        <div className="brand">
          <Mark />
          <div>
            <b>法务工作台</b>
            <span>个人工作空间</span>
          </div>
        </div>
        <nav className="navigation" aria-label="业务导航">
          <div className="nav-label">业务工作区</div>
          <a
            href="#todos"
            className={'nav-link ' + (todoPage ? 'active' : '')}
            aria-current={todoPage ? 'page' : undefined}
            onClick={() => setMenu(false)}
          >
            <Icon name="checkRing" size={20} />
            我的待办
            {todoPage && <span className="nav-dot" />}
          </a>
          {sections.map((item) => (
            <a
              key={item}
              href={'#' + item}
              className={'nav-link ' + (!todoPage && kind === item ? 'active' : '')}
              aria-current={!todoPage && kind === item ? 'page' : undefined}
              onClick={() => setMenu(false)}
            >
              <Icon name={item} size={20} />
              {nouns[item].label}
              {!todoPage && kind === item && <span className="nav-dot" />}
            </a>
          ))}
        </nav>
        <div className="sidebar-bottom">
          <div className="workspace-state">
            <span className="host-icon">
              <Icon name="disk" size={19} />
            </span>
            <div>
              <strong>本机工作区</strong>
              <small>{!settings ? '连接中' : workspace ? '目录已配置' : '待配置目录'}</small>
            </div>
          </div>
          <button className="settings-link" disabled={!settings} onClick={() => openSettings()}>
            <Icon name="settings" size={18} />
            工作台设置
          </button>
        </div>
      </aside>
      <div className="app-main">
        <header className="topbar">
          <div className="crumb">
            <button
              className="mobile-menu icon-btn"
              onClick={() => setMenu(!menu)}
              aria-label="打开导航"
            >
              <Icon name="menu" />
            </button>
            <Icon name="dash" size={15} />
            <span>个人工作台</span>
            <i>/</i>
            <strong>{todoPage ? '我的待办' : labels.label}</strong>
            {projectId !== null && <><i>/</i><span>项目详情</span></>}
          </div>
          <div className="today">
            <Icon name="calendar" size={15} />
            {dateLabel}
          </div>
        </header>
        {todoPage ? (
          <main>
            {settings ? <TodoPage
              key={todoProjectId ?? 'all'}
              token={settings.token}
              subjects={subjects}
              projectId={todoProjectId}
              jumpToNotes={todoNotes}
              revision={tick}
              onOpenProject={openTodoProject}
            /> : connectionState}
          </main>
        ) : projectId !== null ? (
          <main>
            {settings ? <Details
              key={kind + '/' + projectId}
              kind={kind}
              id={projectId}
              fileRevision={fileRevision}
              token={settings.token}
              onClose={() => { window.location.hash = '#' + kind; }}
              showTodos={showProjectTodos}
              edit={(row) => { setDraftFiles([]); setLayer({ mode: 'form', row }); }}
              addFiles={files => void importInto(projectId, files)}
              changed={() => setTick(x => x + 1)}
            /> : connectionState}
          </main>
        ) : <main>
          <div className="page-heading">
            <div>
              <h1>{labels.label}</h1>
              <p>
                {descriptions[kind]}
              </p>
            </div>
            <button className="btn primary main-create" disabled={!settings} onClick={newEntry}>
              <Icon name="plus" size={18} />
              {labels.create}
            </button>
          </div>
          <Notice>
            {settingsError && (
              <>
                {settingsError}{' '}
                <button className="text-btn" onClick={() => setSettingsTick((x) => x + 1)}>
                  重新连接
                </button>
              </>
            )}
          </Notice>
          <div className="metrics">
            <Metric
              label={kind === 'contract' ? '合同审核记录' : labels.record}
              icon={kind}
              value={metricsReady ? all.length : null}
              tone="green"
            />
            <Metric
              label="已索引文件"
              icon="files"
              value={metricsReady ? all.reduce((n, x) => n + (x.file_count ?? 0), 0) : null}
              tone="gold"
            />
            <Metric
              label={matter ? '优先级1项目' : '待定位目录'}
              icon={matter ? 'clock' : 'pin'}
              value={metricsReady ? all.filter((x) => matter ? x.priority === '优先级1' : !x.available).length : null}
              tone="blue"
            />
          </div>
          {statsError && (
            <Notice>
              {statsError}{' '}
              <button className="text-btn" onClick={() => setTick((x) => x + 1)}>
                重新加载
              </button>
            </Notice>
          )}
          <section className="ledger" aria-label={labels.record + '列表'}>
            <div className="ledger-title">
              <h2>{matter ? labels.label + '台账' : kind === 'contract' ? '审核台账' : '档案台账'}</h2>
              <button className="btn small" onClick={refreshIndex} disabled={!workspace || refreshing}>
                <Icon name="refresh" size={15} />
                {refreshing ? '刷新中…' : '刷新索引'}
              </button>
            </div>
            <div className="toolbar">
              <div className="searchbox">
                <Icon name="search" size={17} />
                <input
                  aria-label="搜索记录"
                  placeholder={matter ? '搜索主体、项目、客户或文件名' : '搜索主体、合同编号、项目、单位或文件名'}
                  type="search"
                  value={filters.q}
                  onChange={(e) => change('q', e.target.value)}
                />
              </div>
              <button
                className={'btn filter ' + (advanced || extraCount ? 'engaged' : '')}
                onClick={() => setAdvanced(!advanced)}
                aria-expanded={advanced}
              >
                <Icon name="filter" size={16} />
                筛选{extraCount > 0 && <b>{extraCount}</b>}
              </button>
              {matter && <select aria-label="项目排序" className="matter-sort"
                value={matterSort[kind]} onChange={e => { setMatterSort({ ...matterSort, [kind]: e.target.value }); setPage(1); }}>
                <option value="date">立项日期从新到旧</option>
                <option value="priority">优先级从高到低</option>
                <option value="progress">完成进度从低到高</option>
              </select>}
              {hasFilters && (
                <button className="text-btn clear" onClick={reset}>
                  清空条件
                </button>
              )}
            </div>
            {advanced && (
              <div className="filters">
                <Field label="主体">
                  <select
                    aria-label="主体"
                    value={filters.subject}
                    onChange={(e) => change('subject', e.target.value)}
                  >
                    <option value="">全部主体</option>
                    {subjects.map((name) => <option key={name} value={'name:' + name}>{name}</option>)}
                    <option value="unassigned">待补录</option>
                  </select>
                </Field>
                <Field label={kind === 'archive' ? '合同生效日期起' : '开始日期'}>
                  <DateInput
                    value={filters.date_from}
                    onChange={(e) => change('date_from', e.target.value)}
                  />
                </Field>
                <Field label={kind === 'archive' ? '合同生效日期止' : '结束日期'}>
                  <DateInput
                    value={filters.date_to}
                    onChange={(e) => change('date_to', e.target.value)}
                  />
                </Field>
                <Field label="单位名称">
                  <input
                    value={filters.company}
                    onChange={(e) => change('company', e.target.value)}
                    placeholder="输入单位名称"
                  />
                </Field>
                {!matter && <Field label="销售人员">
                  <input
                    value={filters.sales}
                    onChange={(e) => change('sales', e.target.value)}
                    placeholder="输入姓名"
                  />
                </Field>}
                {matter && <>
                  <Field label="优先级"><select aria-label="优先级" value={filters.priority} onChange={e => change('priority', e.target.value)}>
                    <option value="">全部优先级</option>{[1, 2, 3, 4].map(n => <option key={n}>优先级{n}</option>)}
                  </select></Field>
                  <Field label="完成进度（%）"><input type="number" min="0" max="100" step="1" value={filters.progress} onChange={e => change('progress', e.target.value)} /></Field>
                </>}
                <Field label="最低金额（万元）">
                  <input
                    type="number"
                    min="0"
                    step="any"
                    disabled={!!filters.no_amount}
                    value={filters.amount_min}
                    onChange={(e) => change('amount_min', e.target.value)}
                  />
                </Field>
                <Field label="最高金额（万元）">
                  <input
                    type="number"
                    min="0"
                    step="any"
                    disabled={!!filters.no_amount}
                    value={filters.amount_max}
                    onChange={(e) => change('amount_max', e.target.value)}
                  />
                </Field>
                <Field label="目录状态">
                  <select
                    value={filters.availability}
                    onChange={(e) => change('availability', e.target.value)}
                  >
                    <option value="">全部状态</option>
                    <option value="online">可访问</option>
                    <option value="offline">待定位</option>
                  </select>
                </Field>
                {kind === 'archive' && (
                  <label className="checkbox">
                    <input
                      type="checkbox"
                      checked={!!filters.no_amount}
                      onChange={(e) => change('no_amount', e.target.checked ? 'true' : '')}
                    />
                    仅看未填写金额的档案
                  </label>
                )}
              </div>
            )}
            {kind === 'contract' && (
              <div className="type-tabs" aria-label="按合同类型筛选">
                {['', ...types].map((t) => (
                  <button
                    key={t}
                    className={filters.contract_type === t ? 'selected' : ''}
                    aria-pressed={filters.contract_type === t}
                    onClick={() => change('contract_type', t)}
                  >
                    {t || '全部合同'}
                  </button>
                ))}
              </div>
            )}
            <Notice>{badFilter || error || refreshIssue}</Notice>
            <div className="table-scroll">
              <table>
                <thead>
                  <tr>
                    <th>主体</th>
                    <th>对方单位名称</th>
                    <th>项目名称</th>
                    {matter && <th>最近沟通进展</th>}
                    {kind === 'contract' && <th className="align-center">合同类型</th>}
                    {!matter && <th className="align-center">{dateLabelForPage}</th>}
                    <th className="amount">{matter ? '合同金额（万元）' : '金额（万元）'}</th>
                    {matter ? <>
                      <th className="amount">{collection ? '回款金额（万元）' : '累计回款（万元）'}</th>
                      {collection ? <th>销售姓名</th> : <th className="align-center">完成进度</th>}
                      <th className="align-center">优先级</th>
                    </>
                      : <><th>销售人员</th><th className="align-center">目录状态</th></>}
                    <th className="record-actions">操作</th>
                  </tr>
                </thead>
                <tbody>
                  {!loading &&
                    sliced.map((row) => (
                      <tr key={row.id} data-record-id={row.id} className={hoverRow === String(row.id) ? 'drop-target' : ''}>
                        <td className="subject-cell">
                          {row.subject || <span className="subject-unassigned">待补录</span>}
                        </td>
                        <td className="counterparty-cell">{row.company}</td>
                        <td className="project-cell">
                          <a className="row-title" href={projectHref(row.kind, row.id)}>{row.title}</a>
                          {row.contract_number && <span>{row.contract_number}</span>}
                          {row.matched_files?.map((file) => (
                            <small className="match" key={file}>
                              <Icon name="docs" size={12} />
                              {file}
                            </small>
                          ))}
                        </td>
                        {matter && (
                          <td className="communication-cell">
                            <RecentCommunication communication={row.latest_communication} />
                          </td>
                        )}
                        {kind === 'contract' && (
                          <td className="align-center">
                            <span className={'type-tag t' + types.indexOf(row.contract_type ?? '')}>
                              {row.contract_type}
                            </span>
                          </td>
                        )}
                        {!matter && <td className="numeric align-center">{row.date}</td>}
                        <td className="amount numeric">{row.amount ?? '—'}</td>
                        {matter ? <>
                          <td className="amount numeric">{row.recovered_amount ?? '0'}</td>
                          {collection ? <td className="sales-cell">{row.sales_name || '—'}</td>
                            : <td className="align-center"><div className="matter-percent"><progress value={Number(row.progress ?? 0)} max={100} />{row.progress ?? '0'}%</div></td>}
                          <td className="align-center"><span className={'matter-priority priority-' + row.priority?.slice(-1)}>{row.priority}</span></td>
                        </> : <><td className="sales-cell">{row.sales || '—'}</td><td className="align-center"><Status available={row.available} /></td></>}
                        <td className="record-actions">
                          <a className="text-btn details-link" href={projectHref(row.kind, row.id)}>查看详情</a>
                          <button className="text-btn" onClick={() => { setDraftFiles([]); setLayer({ mode: 'form', row, returnToList: true }); }}>编辑</button>
                          <button className="text-btn delete-link" onClick={() => setLayer({ mode: 'delete', row })}>删除</button>
                        </td>
                      </tr>
                    ))}
                </tbody>
              </table>
            </div>
            {loading ? (
              <div className="empty">
                <div className="spinner" />
                <p>正在读取{labels.record}…</p>
              </div>
            ) : (
              !sliced.length &&
              !(error || badFilter || statsError || settingsError) && (
                <div className="empty">
                  {hasFilters ? (
                    <span className="no-matches">
                      <Icon name="search" size={27} />
                    </span>
                  ) : (
                    <EmptyArt />
                  )}
                  <h3>
                    {hasFilters
                      ? '没有匹配的记录'
                      : '还没有' + (kind === 'contract' ? '合同审核记录' : labels.record)}
                  </h3>
                  <p>
                    {hasFilters
                      ? '调整搜索词或筛选条件后再试。'
                      : workspace
                        ? '新建第一条记录，即可在本机归集项目文件。'
                        : '先选择本机工作目录，即可开始登记和存放文件。'}
                  </p>
                  <button
                    className="empty-action"
                    disabled={!settings}
                    onClick={hasFilters ? reset : workspace ? newEntry : () => openSettings()}
                  >
                    {hasFilters ? '清空筛选条件' : workspace ? labels.create : '设置工作目录'}
                    <Icon name="arrow" size={15} />
                  </button>
                </div>
              )
            )}
            <div className="ledger-footer">
              <span>{loading ? '读取中…' : '共 ' + visible.length + ' 条记录'}{visible.length > 0 && ' · 可将文件拖至项目行'}</span>
              {pageCount > 1 ? (
                <div className="pagination">
                  <button disabled={currentPage === 1} onClick={() => setPage(currentPage - 1)}>
                    上一页
                  </button>
                  <span>
                    {currentPage} / {pageCount}
                  </span>
                  <button disabled={currentPage === pageCount} onClick={() => setPage(currentPage + 1)}>
                    下一页
                  </button>
                </div>
              ) : (
                <span>{matter && matterSort[kind] === 'priority' ? '优先级从高到低'
                  : matter && matterSort[kind] === 'progress' ? '完成进度从低到高' : '按' + dateLabelForPage + '倒序'}</span>
              )}
            </div>
          </section>
          <div className="storage-foot">
            <span>
              <Icon name="folder" size={14} />
              <span title={workspace ?? ''}>{workspace || '未设置工作目录'}</span>
            </span>
            <button className="text-btn" disabled={!settings} onClick={() => openSettings('backup')}>
              <Icon name="backup" size={15} />
              备份与恢复
            </button>
          </div>
        </main>}
      </div>
      {note && (
        <div className="toast" role="status">
          <Icon name="checkRing" size={17} />
          {note}
          <button onClick={() => setNote('')} aria-label="关闭提示">
            <Icon name="close" size={14} />
          </button>
        </div>
      )}
      {layer?.mode === 'settings' && settings && (
        <SettingsDialog
          initial={settings}
          firstTab={layer.firstTab}
          updated={setSettings}
          onClose={() => setLayer(layer.thenCreate && settings.workspace ? { mode: 'form' } : null)}
        />
      )}
      {layer?.mode === 'form' && settings && (
        <ProjectForm
          kind={layer.row?.kind ?? kind}
          token={settings.token}
          entry={layer.row}
          subjects={subjects}
          manageSubjects={() => setLayer({ ...layer, managingSubjects: true })}
          attachments={<div className="draft-drop">
            <label>拖入文件，或<span>选择文件</span><input type="file" multiple onChange={e => {
              const files = Array.from(e.currentTarget.files ?? []); setDraftFiles(items => [...items, ...files]); e.currentTarget.value = '';
            }} /></label>
            {draftFiles.length > 0 && <ul>{draftFiles.map((file, i) => <li key={i}>{file.name}
              <button type="button" className="text-btn" onClick={() => setDraftFiles(items => items.filter((_, index) => index !== i))}>移除</button></li>)}</ul>}
            {draftFiles.length > 0 && <small>保存登记后存入项目文件夹。</small>}
          </div>}
          onClose={() => {
            setDraftFiles([]);
            setLayer(null);
          }}
          onSave={(entry) => {
            setTick((x) => x + 1);
            setFileRevision(x => x + 1);
            setNote(layer.row ? '登记信息已更新。' : '记录已创建。');
            const files = draftFiles;
            const destination = layer.returnToList ? undefined : projectHref(entry.kind, entry.id);
            setDraftFiles([]);
            if (files.length) {
              void importInto(entry.id, files, destination);
            } else {
              setLayer(null);
              if (destination) window.location.hash = destination;
            }
          }}
        />
      )}
      {layer?.mode === 'form' && layer.managingSubjects && settings && (
        <SettingsDialog
          initial={settings}
          firstTab="subjects"
          updated={setSettings}
          onClose={() => setLayer({ ...layer, managingSubjects: false })}
        />
      )}
      {layer?.mode === 'delete' && settings && <DeleteRecord row={layer.row} token={settings.token}
        cancel={() => setLayer(null)} done={() => { setLayer(null); setTick(x => x + 1); setNote('已删除台账记录，本地文件已保留。'); }} />}
      {layer?.mode === 'destination' && <ChooseDestination rows={all.filter(row => row.kind === kind)} files={layer.files}
        cancel={() => setLayer(null)} select={row => void importInto(row.id, layer.files)} />}
      {layer?.mode === 'import' && <Modal title="存入项目文件夹" locked={!!progress}
        onClose={() => finishImport(layer)}>
        <div className="modal-body import-result" role="status">{progress || importResult}</div>
        {!progress && <div className="modal-footer"><button className="btn" onClick={() => finishImport(layer)}>完成</button></div>}
      </Modal>}
    </div>
  );
}
createRoot(document.getElementById('root')!).render(<App />);
