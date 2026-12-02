import { useEffect, useRef, useState, type FormEvent } from 'react';
import { api, Field, Icon, Modal, msg, Notice, nouns, type Kind } from './shared';

export interface TodoProject {
  id: number;
  kind: Kind;
  title: string;
  subject: string;
  contract_number: string;
  company: string;
}
export interface Todo {
  id: number;
  title: string;
  note: string;
  due_date: string | null;
  done: boolean;
  project: TodoProject | null;
}
export const ledgerKinds: Kind[] = ['contract', 'archive', 'collection', 'litigation'];
export function projectIdentity(project: TodoProject) {
  return [
    nouns[project.kind].label,
    project.contract_number || '编号待补录',
    project.subject || '主体待补录',
  ].join(' · ');
}

interface Props {
  token: string;
  todo?: Todo;
  defaultProject?: TodoProject | null;
  onClose: () => void;
  onSaved: (saved: Todo) => void;
}
export default function TodoEditor({ token, todo, defaultProject, onClose, onSaved }: Props) {
  const initialProject = todo ? todo.project : defaultProject;
  const [title, setTitle] = useState(todo?.title ?? '');
  const [note, setNote] = useState(todo?.note ?? '');
  const [dueDate, setDueDate] = useState(todo?.due_date ?? '');
  const [kind, setKind] = useState<Kind | ''>(initialProject?.kind ?? '');
  const [projectId, setProjectId] = useState<number | null>(initialProject?.id ?? null);
  const [catalog, setCatalog] = useState<{ kind: Kind; items: TodoProject[] } | null>(null);
  const [lookupError, setLookupError] = useState('');
  const [retry, setRetry] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const locked = useRef(false);
  const request = useRef({ signature: '', id: '' });
  useEffect(() => {
    setLookupError('');
    setCatalog(null);
    if (!kind) return;
    const controller = new AbortController();
    api<TodoProject[]>('/records?kind=' + kind, { signal: controller.signal })
      .then((items) => {
        if (!controller.signal.aborted) setCatalog({ kind, items });
      })
      .catch((err) => {
        if (!controller.signal.aborted) setLookupError(msg(err));
      });
    return () => controller.abort();
  }, [kind, retry]);
  const items =
    catalog?.kind === kind ? catalog.items : initialProject?.kind === kind ? [initialProject] : [];
  const validProject = !kind || items.some((item) => item.id === projectId);
  const ready = title.trim().length > 0 && validProject;
  async function save(event: FormEvent) {
    event.preventDefault();
    if (locked.current || !ready) return;
    setBusy(true);
    locked.current = true;
    setError('');
    const payload = {
      title: title.trim(),
      note: note.trim(),
      due_date: dueDate || null,
      record_id: projectId,
    };
    try {
      let saved: Todo;
      if (todo) {
        const changes: Partial<typeof payload> = {};
        if (payload.title !== todo.title) changes.title = payload.title;
        if (payload.note !== (todo.note || '')) changes.note = payload.note;
        if (payload.due_date !== todo.due_date) changes.due_date = payload.due_date;
        if (payload.record_id !== (todo.project?.id ?? null)) changes.record_id = payload.record_id;
        saved = Object.keys(changes).length
          ? await api<Todo>('/todos/' + todo.id, { method: 'PATCH', data: changes, token })
          : todo;
      } else {
        const signature = JSON.stringify(payload);
        if (request.current.signature !== signature)
          request.current = { signature, id: crypto.randomUUID() };
        saved = await api<Todo>('/todos', {
          data: { ...payload, done: false, request_id: request.current.id },
          token,
        });
      }
      onSaved(saved);
    } catch (err) {
      setError(msg(err));
    } finally {
      locked.current = false;
      setBusy(false);
    }
  }
  return (
    <Modal title={todo ? '编辑待办' : '新增待办'} onClose={onClose} locked={busy}>
      <form onSubmit={save}>
        <div className="modal-body">
          <fieldset disabled={busy} className="field-grid entry-fields todo-fields">
            <Field full label="标题">
              <input
                required
                maxLength={200}
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder="填写要完成的事项"
              />
            </Field>
            <Field full label="备注" optional>
              <textarea
                rows={3}
                maxLength={10000}
                value={note}
                onChange={(e) => setNote(e.target.value)}
              />
            </Field>
            <Field label="截止日期" optional>
              <input type="date" value={dueDate} onChange={(e) => setDueDate(e.target.value)} />
            </Field>
            <Field label="关联台账">
              <select
                aria-label="关联台账"
                value={kind}
                onChange={(e) => {
                  setKind(e.target.value as Kind | '');
                  setProjectId(null);
                  setError('');
                }}
              >
                <option value="">独立待办</option>
                {ledgerKinds.map((key) => (
                  <option value={key} key={key}>
                    {nouns[key].label}
                  </option>
                ))}
              </select>
            </Field>
            {kind && (
              <Field full label="关联项目">
                <select
                  required
                  aria-label="关联项目"
                  value={validProject ? (projectId ?? '') : ''}
                  onChange={(e) => setProjectId(e.target.value ? Number(e.target.value) : null)}
                >
                  <option value="">
                    {catalog?.kind === kind
                      ? items.length
                        ? '请选择项目'
                        : '该台账暂无项目'
                      : lookupError
                        ? '未能读取项目'
                        : '正在读取项目…'}
                  </option>
                  {items.map((item) => (
                    <option value={item.id} key={item.id}>
                      {[
                        item.title,
                        item.contract_number || '编号待补录',
                        item.subject || '主体待补录',
                        item.company,
                      ]
                        .filter(Boolean)
                        .join(' · ')}
                    </option>
                  ))}
                </select>
              </Field>
            )}
          </fieldset>
          {kind && lookupError && (
            <Notice>
              {lookupError}{' '}
              <button type="button" className="text-btn" onClick={() => setRetry((x) => x + 1)}>
                重试
              </button>
            </Notice>
          )}
          <Notice>{error}</Notice>
        </div>
        <div className="modal-footer">
          <button type="button" className="btn" onClick={onClose} disabled={busy}>
            取消
          </button>
          <button className="btn primary" disabled={busy || !ready}>
            <Icon name="check" size={15} />
            {busy ? '保存中…' : todo ? '保存修改' : '保存待办'}
          </button>
        </div>
      </form>
    </Modal>
  );
}
