import { useCallback, useEffect, useRef, useState } from 'react';
import { api, Icon, ledgerKinds, localDate, Modal, msg, Notice, nouns, projectTitle, type Kind } from './shared';
import TodoEditor, { projectIdentity, type Todo } from './TodoEditor';
import { projectLabel, type TodoProject } from './TodoProjectPicker';
import QuickNotes from './QuickNotes';
import './todo-page.css';
export type { TodoProject } from './TodoProjectPicker';

interface Props {
  token: string;
  subjects: string[];
  projectId: number | null;
  jumpToNotes: boolean;
  onOpenProject: (project: TodoProject) => void;
  revision: number;
}
type Mode = 'detail' | 'edit' | 'delete';
type DialogState = { mode: 'new' } | { mode: Mode; id: number };
type Status = '' | 'open' | 'done';
const statuses: [Status, string][] = [
  ['', '全部'],
  ['open', '未完成'],
  ['done', '已完成'],
];
const deadlineCards = [
  { key: 'all', label: '全部待办', icon: 'checkRing' },
  { key: 'today', label: '今日截止', icon: 'calendar' },
  { key: 'soon', label: '即将截止', icon: 'clock' },
  { key: 'overdue', label: '已经过期', icon: 'info' },
] as const;
type DeadlineCard = (typeof deadlineCards)[number]['key'];
type Deadline = Exclude<DeadlineCard, 'all'>;
const upcomingDays = 3;

function deadlineGroup(todo: Todo, today: string, upcomingEnd: string): Deadline | null {
  if (todo.done || !todo.due_date) return null;
  if (todo.due_date < today) return 'overdue';
  if (todo.due_date === today) return 'today';
  return todo.due_date <= upcomingEnd ? 'soon' : null;
}

function ProjectLink({ project, open, showFullName = false }: {
  project: TodoProject;
  open: (p: TodoProject) => void;
  showFullName?: boolean;
}) {
  const label = showFullName ? projectLabel(project) : projectTitle(project);
  return (
    <div className="todo-project-link">
      <button type="button" className="text-btn" onClick={() => open(project)}>
        {label}
        <Icon name="open" size={12} />
      </button>
      {!showFullName && <small>{projectIdentity(project)}</small>}
    </div>
  );
}
function TodoDialog({
  id,
  initialMode,
  token,
  subjects,
  openProject,
  close,
  updated,
}: {
  id: number;
  initialMode: Mode;
  token: string;
  subjects: string[];
  openProject: Props['onOpenProject'];
  close: () => void;
  updated: (todo: Todo | null, message: string) => void;
}) {
  const [todo, setTodo] = useState<Todo | null>(null);
  const [mode, setMode] = useState<Mode>(initialMode);
  const [retry, setRetry] = useState(0),
    [loading, setLoading] = useState(true);
  const [error, setError] = useState(''),
    [busy, setBusy] = useState(false);
  const lock = useRef(false);
  useEffect(() => {
    const controller = new AbortController();
    setError('');
    setLoading(true);
    api<Todo>('/todos/' + id, { signal: controller.signal })
      .then((data) => {
        if (!controller.signal.aborted) setTodo(data);
      })
      .catch((err) => {
        if (!controller.signal.aborted) setError(msg(err));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [id, retry]);
  function cancelAction() {
    if (initialMode === 'detail') {
      setError('');
      setMode('detail');
    } else close();
  }
  async function changeStatusOrDelete(remove: boolean) {
    if (!todo || lock.current) return;
    lock.current = true;
    setBusy(true);
    setError('');
    try {
      if (remove) {
        await api('/todos/' + id, { method: 'DELETE', token });
        updated(null, '待办已删除。');
        close();
      } else {
        const saved = await api<Todo>('/todos/' + id, {
          method: 'PATCH',
          data: { done: !todo.done },
          token,
        });
        setTodo(saved);
        updated(saved, saved.done ? '已标为完成。' : '已恢复为未完成。');
      }
    } catch (err) {
      setError(msg(err));
    } finally {
      lock.current = false;
      setBusy(false);
    }
  }
  if (mode === 'edit' && todo)
    return (
      <TodoEditor
        token={token}
        subjects={subjects}
        todo={todo}
        onClose={cancelAction}
        onSaved={(saved) => {
          updated(saved, '待办已更新。');
          close();
        }}
      />
    );
  const removing = mode === 'delete',
    title = removing ? '删除待办' : mode === 'edit' ? '编辑待办' : '待办详情';
  return (
    <Modal title={title} onClose={close} locked={busy}>
      <div className="modal-body">
        <Notice>{error}</Notice>
        {!todo ? (
          <div className="loading">
            {loading ? (
              '正在读取待办…'
            ) : (
              <button className="btn" onClick={() => setRetry((x) => x + 1)}>
                重新读取
              </button>
            )}
          </div>
        ) : removing ? (
          <p className="todo-delete-question">确定删除“{todo.title}”吗？</p>
        ) : (
          <>
            <div className="todo-detail-title">
              <h3>{todo.title}</h3>
              <span className={'todo-state ' + (todo.done ? 'finished' : '')}>
                {todo.done ? '已完成' : '未完成'}
              </span>
            </div>
            <dl className="detail-fields todo-detail-fields">
              <div>
                <dt>截止日期</dt>
                <dd>{todo.due_date || '无截止日期'}</dd>
              </div>
              <div>
                <dt>关联项目</dt>
                <dd>
                  {todo.project ? (
                    <ProjectLink
                      project={todo.project}
                      open={(project) => {
                        close();
                        openProject(project);
                      }}
                    />
                  ) : (
                    '独立待办'
                  )}
                </dd>
              </div>
              <div className="todo-detail-note">
                <dt>备注</dt>
                <dd>{todo.note || '—'}</dd>
              </div>
            </dl>
          </>
        )}
      </div>
      <div className="modal-footer todo-dialog-actions">
        {!todo ? (
          <button className="btn" onClick={close}>
            关闭
          </button>
        ) : removing ? (
          <>
            <button className="btn" disabled={busy} onClick={cancelAction}>
              取消
            </button>
            <button
              className="btn delete-confirm"
              disabled={busy}
              onClick={() => changeStatusOrDelete(true)}
            >
              {busy ? '正在删除…' : '确认删除'}
            </button>
          </>
        ) : (
          <>
            <button
              className="text-btn todo-delete"
              disabled={busy}
              onClick={() => {
                setMode('delete');
                setError('');
              }}
            >
              删除
            </button>
            <button
              className="btn"
              disabled={busy}
              onClick={() => {
                setMode('edit');
                setError('');
              }}
            >
              <Icon name="edit" size={15} />
              编辑
            </button>
            <button className="btn primary" disabled={busy} onClick={() => changeStatusOrDelete(false)}>
              <Icon name={todo.done ? 'backup' : 'check'} size={15} />
              {todo.done ? '撤销完成' : '标为完成'}
            </button>
          </>
        )}
      </div>
    </Modal>
  );
}

const pageSize = 15;
function TodoList({ token, subjects, projectId, onOpenProject, revision, onReady }: Props & { onReady?: () => void }) {
  const [status, setStatus] = useState<Status>(''),
    [q, setQuery] = useState(''),
    [kind, setKind] = useState<Kind | ''>('');
  const [deadline, setDeadline] = useState<Deadline | null>(null);
  const [today, setToday] = useState(localDate);
  const [rows, setRows] = useState<Todo[]>([]),
    [loading, setLoading] = useState(true),
    [listError, setListError] = useState('');
  const [scope, setScope] = useState<TodoProject | null>(null),
    [scopeError, setScopeError] = useState('');
  const [scopeRetry, setScopeRetry] = useState(0);
  const [refresh, setRefresh] = useState(0),
    [page, setPage] = useState(1);
  const [dialog, setDialog] = useState<DialogState | null>(null);
  const [notice, setNotice] = useState(''),
    [actionError, setActionError] = useState('');
  const [pending, setPending] = useState<number | null>(null),
    lock = useRef(false);
  const qs = new URLSearchParams();
  if (q.trim()) qs.set('q', q.trim());
  if (projectId !== null) qs.set('record_id', String(projectId));
  else if (kind) qs.set('kind', kind);
  const query = qs.toString();
  const lastQuery = useRef('');
  useEffect(() => {
    const refreshDate = () => setToday(localDate());
    const timer = window.setInterval(refreshDate, 30_000);
    window.addEventListener('focus', refreshDate);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener('focus', refreshDate);
    };
  }, []);
  useEffect(() => {
    if (projectId === null) {
      setScope(null);
      setScopeError('');
      return;
    }
    const controller = new AbortController();
    setScopeError('');
    api<TodoProject>('/records/' + projectId, { signal: controller.signal })
      .then((value) => {
        if (!controller.signal.aborted) setScope(value);
      })
      .catch((err) => {
        if (!controller.signal.aborted) {
          setScope(null);
          setScopeError(msg(err));
        }
      });
    return () => controller.abort();
  }, [projectId, revision, scopeRetry]);
  useEffect(() => {
    const controller = new AbortController();
    setListError('');
    const changed = lastQuery.current !== query;
    if (changed) {
      setRows([]);
      setPage(1);
    }
    lastQuery.current = query;
    setLoading(true);
    const timer = setTimeout(
      () => {
        api<Todo[]>('/todos' + (query ? '?' + query : ''), { signal: controller.signal })
          .then((value) => {
            if (!controller.signal.aborted) setRows(value);
          })
          .catch((err) => {
            if (!controller.signal.aborted) {
              setListError(msg(err));
              setRows([]);
            }
          })
          .finally(() => {
            if (!controller.signal.aborted) setLoading(false);
          });
      },
      changed && q.trim() ? 160 : 0,
    );
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [query, revision, refresh]);
  useEffect(() => {
    if (!loading) onReady?.();
  }, [loading, onReady]);
  useEffect(() => {
    if (!notice) return;
    const timer = setTimeout(() => setNotice(''), 4200);
    return () => clearTimeout(timer);
  }, [notice]);
  function updated(todo: Todo | null, message: string) {
    setRefresh((n) => n + 1);
    setActionError('');
    if (todo && projectId !== null && todo.project?.id !== projectId) message += ' 可在全部待办中查看。';
    setNotice(message);
  }
  async function toggle(todo: Todo) {
    if (lock.current) return;
    lock.current = true;
    setPending(todo.id);
    setActionError('');
    try {
      const saved = await api<Todo>('/todos/' + todo.id, {
        method: 'PATCH',
        data: { done: !todo.done },
        token,
      });
      setRows((current) => current.map((row) => (row.id === saved.id ? saved : row)));
      updated(saved, saved.done ? '已标为完成。' : '已恢复为未完成。');
    } catch (err) {
      setActionError(msg(err));
    } finally {
      lock.current = false;
      setPending(null);
    }
  }
  const scoped = projectId !== null;
  const activeStatus = deadline ? 'open' : status;
  const upcoming = new Date(today + 'T12:00:00');
  upcoming.setDate(upcoming.getDate() + upcomingDays);
  const upcomingEnd = localDate(upcoming);
  const counts: Record<DeadlineCard, number> = { all: rows.length, today: 0, soon: 0, overdue: 0 };
  const matching: Todo[] = [];
  for (const todo of rows) {
    const group = deadlineGroup(todo, today, upcomingEnd);
    if (group) counts[group] += 1;
    if (deadline ? group === deadline : !status || todo.done === (status === 'done')) matching.push(todo);
  }
  const filtered = Boolean(q.trim() || status || kind || deadline);
  const pages = Math.max(1, Math.ceil(matching.length / pageSize)),
    currentPage = Math.min(page, pages);
  const displayed = matching.slice((currentPage - 1) * pageSize, currentPage * pageSize);
  function reset() {
    setQuery('');
    setStatus('');
    setKind('');
    setDeadline(null);
    setPage(1);
  }
  return (
    <section className="todo-page" aria-labelledby="todo-items-title">
      {scoped && (
        <a href="#todos" className="todo-return">
          <Icon name="arrow" size={15} />
          返回全部待办
        </a>
      )}
      <header className={scoped ? 'page-heading' : 'todo-workspace-heading'}>
        {scoped ? (
          <div>
            <h1 id="todo-items-title">项目待办</h1>
            {scope ? <ProjectLink project={scope} open={onOpenProject} /> : (
              <p>{scopeError ? '暂无法读取关联项目' : '正在读取关联项目…'}</p>
            )}
          </div>
        ) : <h2 id="todo-items-title">待办事项</h2>}
      </header>
      {scopeError && (
        <Notice>
          {scopeError}{' '}
          <button className="text-btn" onClick={() => setScopeRetry((x) => x + 1)}>
            重试
          </button>
        </Notice>
      )}
      <div className="todo-deadline-cards" role="group" aria-label="待办概览及筛选">
        {deadlineCards.map(({ key, label, icon }) => (
          <button
            key={key}
            className="todo-deadline-card"
            data-deadline={key}
            type="button"
            aria-pressed={key === 'all' ? !activeStatus : deadline === key}
            onClick={() => {
              if (key === 'all') {
                setStatus('');
                setDeadline(null);
              } else {
                setDeadline((current) => current === key ? null : key);
              }
              setPage(1);
            }}
          >
            <span className="todo-deadline-icon"><Icon name={icon} size={20} /></span>
            <span className="todo-deadline-content">
              <span>{label}{key === 'soon' && <small>未来 {upcomingDays} 天</small>}</span>
              <strong>{loading || listError ? '—' : counts[key]}</strong>
            </span>
          </button>
        ))}
      </div>
      <section className="ledger todo-ledger" aria-label="待办列表">
        <div className="ledger-title">
          <div className="todo-list-heading">
            <h2>待办列表</h2>
            <span className="todo-count">{loading ? '读取中…' : matching.length + ' 项'}</span>
          </div>
          <button
            type="button"
            className="btn primary small"
            disabled={scoped && !scope}
            onClick={() => {
              setDialog({ mode: 'new' });
              setActionError('');
            }}
          >
            <Icon name="plus" size={15} />
            新增待办
          </button>
        </div>
        <div className="toolbar todo-toolbar">
          <div className="searchbox">
            <Icon name="search" size={16} />
            <input
              type="search"
              value={q}
              onChange={(e) => setQuery(e.target.value)}
              aria-label="搜索待办"
              placeholder="搜索待办、备注、项目或编号"
            />
          </div>
          {!scoped && (
            <select
              aria-label="筛选关联台账"
              className="todo-origin-filter"
              value={kind}
              onChange={(e) => setKind(e.target.value as Kind | '')}
            >
              <option value="">全部来源</option>
              {ledgerKinds.map((k) => (
                <option key={k} value={k}>
                  {nouns[k].label}
                </option>
              ))}
            </select>
          )}
          {filtered && (
            <button type="button" className="text-btn" onClick={reset}>
              清空条件
            </button>
          )}
        </div>
        <div className="type-tabs" aria-label="按待办状态筛选">
          {statuses.map(([value, label]) => (
            <button
              type="button"
              key={value}
              className={activeStatus === value ? 'selected' : ''}
              aria-pressed={activeStatus === value}
              onClick={() => {
                setStatus(value);
                setDeadline(null);
                setPage(1);
              }}
            >
              {label}
            </button>
          ))}
        </div>
        <Notice>{actionError}</Notice>
        {listError ? (
          <div className="todo-list-error">
            <Notice>
              {listError}{' '}
              <button className="text-btn" onClick={() => setRefresh((x) => x + 1)}>
                重新读取
              </button>
            </Notice>
          </div>
        ) : !matching.length ? (
          <div className="empty todo-empty">
            {loading ? (
              <>
                <div className="spinner" />
                <p>正在读取待办…</p>
              </>
            ) : (
              <>
                <span className="todo-empty-icon">
                  <Icon name={filtered ? 'search' : 'checkRing'} size={27} />
                </span>
                <h3>{filtered ? '没有匹配的待办' : scoped ? '该项目暂无待办' : '暂无待办'}</h3>
                <p>{filtered ? '可调整搜索词或筛选条件。' : '点击“新增待办”登记需要跟进的事项。'}</p>
              </>
            )}
          </div>
        ) : (
          <>
            <div className="todo-columns" aria-hidden="true">
              <span className="align-center">状态</span>
              <span>待办事项</span>
              <span>关联项目</span>
              <span className="align-center">截止日期</span>
              <span className="align-end">操作</span>
            </div>
            <ul className="todo-list">
              {displayed.map((todo) => (
                <li key={todo.id} data-todo-id={todo.id} className={todo.done ? 'finished' : ''}>
                  <input
                    type="checkbox"
                    className="todo-check"
                    checked={todo.done}
                    disabled={pending !== null}
                    aria-label={(todo.done ? '撤销完成：' : '标为完成：') + todo.title}
                    onChange={() => toggle(todo)}
                  />
                  <div className="todo-title-cell">
                    <button
                      className="row-title"
                      type="button"
                      onClick={() => setDialog({ mode: 'detail', id: todo.id })}
                    >
                      {todo.title}
                    </button>
                    {todo.note && <p title={todo.note}>{todo.note}</p>}
                  </div>
                  <div className="todo-project-cell">
                    {todo.project ? (
                      <ProjectLink project={todo.project} open={onOpenProject} showFullName />
                    ) : (
                      <span className="todo-independent">独立待办</span>
                    )}
                  </div>
                  <span
                    className={
                      'todo-due align-center ' +
                      (!todo.done && todo.due_date && todo.due_date < today ? 'overdue' : '')
                    }
                  >
                    {todo.due_date ? (
                      <>
                        <time dateTime={todo.due_date}>{todo.due_date}</time>
                        {!todo.done && todo.due_date < today && <small>已逾期</small>}
                      </>
                    ) : (
                      <span>无截止日期</span>
                    )}
                  </span>
                  <div className="todo-row-actions">
                    <button
                      type="button"
                      className="text-btn"
                      disabled={pending === todo.id}
                      onClick={() => setDialog({ mode: 'edit', id: todo.id })}
                    >
                      编辑
                    </button>
                    <button
                      type="button"
                      className="text-btn todo-delete"
                      disabled={pending === todo.id}
                      onClick={() => setDialog({ mode: 'delete', id: todo.id })}
                    >
                      删除
                    </button>
                  </div>
                </li>
              ))}
            </ul>
          </>
        )}
        {pages > 1 && (
          <div className="ledger-footer">
            <span>共 {matching.length} 项待办</span>
            <div className="pagination">
              <button disabled={currentPage === 1} onClick={() => setPage(currentPage - 1)}>
                上一页
              </button>
              <span>
                {currentPage} / {pages}
              </span>
              <button disabled={currentPage === pages} onClick={() => setPage(currentPage + 1)}>
                下一页
              </button>
            </div>
          </div>
        )}
      </section>
      {notice && (
        <div className="toast" role="status">
          <Icon name="checkRing" size={16} />
          {notice}
          <button aria-label="关闭提示" onClick={() => setNotice('')}>
            <Icon name="close" size={14} />
          </button>
        </div>
      )}
      {dialog?.mode === 'new' && (
        <TodoEditor
          token={token}
          subjects={subjects}
          defaultProject={scope}
          onClose={() => setDialog(null)}
          onSaved={(saved) => {
            updated(saved, '待办已创建。');
            setDialog(null);
          }}
        />
      )}
      {dialog && dialog.mode !== 'new' && (
        <TodoDialog
          key={dialog.id}
          id={dialog.id}
          initialMode={dialog.mode}
          token={token}
          subjects={subjects}
          openProject={onOpenProject}
          close={() => setDialog(null)}
          updated={updated}
        />
      )}
    </section>
  );
}

function scrollToNotes() {
  const region = document.getElementById('quick-notes');
  region?.focus({ preventScroll: true });
  region?.scrollIntoView({ block: 'start' });
}

export default function TodoPage(props: Props) {
  const { projectId, jumpToNotes, token, subjects, onOpenProject } = props;
  const [listReady, setListReady] = useState(false);
  const markListReady = useCallback(() => setListReady(true), []);
  useEffect(() => {
    if (jumpToNotes && listReady) scrollToNotes();
  }, [jumpToNotes, listReady]);
  if (projectId !== null) return <TodoList {...props} />;

  return (
    <div className="todo-workspace">
      <header className="page-heading">
        <div>
          <h1>我的待办</h1>
          <p>安排待办事项，记录项目沟通进展。</p>
        </div>
        <button type="button" className="btn small todo-notes-jump" onClick={scrollToNotes}>
          <Icon name="edit" size={15} />
          记一条
        </button>
      </header>
      <div className="todo-workspace-grid">
        <TodoList {...props} onReady={markListReady} />
        <QuickNotes token={token} subjects={subjects} onOpenProject={onOpenProject} />
      </div>
    </div>
  );
}
