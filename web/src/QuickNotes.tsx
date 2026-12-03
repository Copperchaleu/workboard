import { useEffect, useRef, useState, type FormEvent } from 'react';
import { api, DateInput, Field, Icon, localDate, msg, Notice, nouns, type Kind } from './shared';
import { ledgerKinds } from './TodoEditor';
import TodoProjectPicker, { projectLabel, type TodoProject } from './TodoProjectPicker';

export interface QuickNote {
  id: number;
  event_date: string;
  note: string;
  project: TodoProject;
}
export interface QuickNotePage {
  items: QuickNote[];
  has_more: boolean;
}

interface Props {
  token: string;
  subjects: string[];
  onOpenProject: (project: TodoProject) => void;
}

export default function QuickNotes({ token, subjects, onOpenProject }: Props) {
  const [kind, setKind] = useState<Kind | ''>('');
  const [project, setProject] = useState<TodoProject | null>(null);
  const [date, setDate] = useState<string | null>(null);
  const [note, setNote] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [saved, setSaved] = useState(false);
  const [page, setPage] = useState(1);
  const [history, setHistory] = useState<QuickNotePage | null>(null);
  const [historyError, setHistoryError] = useState('');
  const [revision, setRevision] = useState(0);
  const request = useRef({ signature: '', id: '' });
  const lock = useRef(false);
  const noteInput = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    const controller = new AbortController();
    setHistoryError('');
    api<QuickNotePage>('/quick-notes?page=' + page, { signal: controller.signal })
      .then((result) => {
        if (!controller.signal.aborted) setHistory(result);
      })
      .catch((err) => {
        if (!controller.signal.aborted) setHistoryError(msg(err));
      });
    return () => controller.abort();
  }, [page, revision]);

  const eventDate = date ?? localDate();
  const ready = Boolean(project && eventDate && note.trim());
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (lock.current || !ready || !project) return;
    lock.current = true;
    setSaving(true);
    setSaved(false);
    setError('');
    const data = { record_id: project.id, event_date: eventDate, note: note.trim() };
    const signature = JSON.stringify(data);
    if (request.current.signature !== signature) {
      request.current = { signature, id: crypto.randomUUID() };
    }
    try {
      await api<QuickNote>('/quick-notes', { data: { ...data, request_id: request.current.id }, token });
      request.current = { signature: '', id: '' };
      setNote('');
      setSaved(true);
      setHistory(null);
      setPage(1);
      setRevision((value) => value + 1);
    } catch (err) {
      setError(msg(err));
    } finally {
      lock.current = false;
      setSaving(false);
    }
  }

  function changePage(next: number) {
    setHistory(null);
    setPage(next);
  }

  return (
    <section className="quick-notes-page" id="quick-notes" aria-labelledby="quick-notes-title" tabIndex={-1}>
      <header className="todo-workspace-heading">
        <h2 id="quick-notes-title">随心记</h2>
      </header>
      <div className="quick-notes-layout">
        <section className="ledger quick-note-panel" aria-label="记录沟通">
          <h2>记录沟通</h2>
          <form onSubmit={save}>
            <fieldset className="entry-fields field-grid" disabled={saving}>
              <Field label="关联台账">
                <select value={kind} onChange={(event) => {
                  setKind(event.target.value as Kind | '');
                  setProject(null);
                  setSaved(false);
                }}>
                  <option value="">请选择台账</option>
                  {ledgerKinds.map((key) => <option key={key} value={key}>{nouns[key].label}</option>)}
                </select>
              </Field>
              <Field label="沟通日期">
                <DateInput value={eventDate} onChange={(event) => {
                  setDate(event.target.value);
                  setSaved(false);
                }} required />
              </Field>
              {kind && (
                <TodoProjectPicker key={kind} kind={kind} subjects={subjects} project={project} collapseOnSelect
                  onSelect={(item) => {
                    setProject(item);
                    setSaved(false);
                    noteInput.current?.focus();
                  }} />
              )}
              <Field full label="沟通进展">
                <textarea ref={noteInput} required rows={5} maxLength={10000} value={note}
                  onChange={(event) => {
                    setNote(event.target.value);
                    setSaved(false);
                  }} placeholder="记录沟通内容、对方反馈或下一步安排" />
              </Field>
            </fieldset>
            <Notice>{error}</Notice>
            <div className="quick-note-actions">
              <button type="submit" className="btn primary" disabled={saving || !ready}>
                <Icon name="check" size={16} />
                {saving ? '正在保存…' : '保存记录'}
              </button>
              {saved && <span className="quick-note-saved" role="status">沟通记录已保存。</span>}
            </div>
          </form>
        </section>
        <section className="ledger quick-note-panel" aria-label="最近记录">
          <h2>最近记录</h2>
          {historyError && (
            <Notice>
              {historyError}{' '}
              <button type="button" className="text-btn" onClick={() => setRevision((value) => value + 1)}>重试</button>
            </Notice>
          )}
          {history?.items.length ? (
            <ul className="quick-note-list">
              {history.items.map((item) => (
                <li key={item.id}>
                  <time dateTime={item.event_date}>{item.event_date}</time>
                  <button type="button" className="text-btn" onClick={() => onOpenProject(item.project)}>
                    {projectLabel(item.project)}
                    <Icon name="open" size={13} />
                  </button>
                  <p>{item.note}</p>
                </li>
              ))}
            </ul>
          ) : !historyError && (
            <p className="hint" role="status">{history ? '暂无沟通记录。' : '正在读取沟通记录…'}</p>
          )}
          {(page > 1 || history?.has_more) && (
            <div className="pagination quick-note-pagination" aria-label="沟通记录分页">
              <button type="button" disabled={page === 1 || !history} onClick={() => changePage(page - 1)}>上一页</button>
              <span>第 {page} 页</span>
              <button type="button" disabled={!history?.has_more} onClick={() => changePage(page + 1)}>下一页</button>
            </div>
          )}
        </section>
      </div>
    </section>
  );
}
