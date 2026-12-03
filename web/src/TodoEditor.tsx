import { useRef, useState, type FormEvent } from 'react';
import { api, DateInput, Field, Icon, Modal, msg, Notice, nouns, type Kind } from './shared';
import TodoProjectPicker, { type TodoProject } from './TodoProjectPicker';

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
  subjects: string[];
  todo?: Todo;
  defaultProject?: TodoProject | null;
  onClose: () => void;
  onSaved: (saved: Todo) => void;
}
export default function TodoEditor({ token, subjects, todo, defaultProject, onClose, onSaved }: Props) {
  const initialProject = todo ? todo.project : defaultProject;
  const [title, setTitle] = useState(todo?.title ?? '');
  const [note, setNote] = useState(todo?.note ?? '');
  const [dueDate, setDueDate] = useState(todo?.due_date ?? '');
  const [kind, setKind] = useState<Kind | ''>(initialProject?.kind ?? '');
  const [project, setProject] = useState<TodoProject | null>(initialProject ?? null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const locked = useRef(false);
  const request = useRef({ signature: '', id: '' });
  const ready = title.trim().length > 0 && (!kind || project?.kind === kind);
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
      record_id: project?.id ?? null,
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
              <DateInput value={dueDate} onChange={(e) => setDueDate(e.target.value)} />
            </Field>
            <Field label="关联台账">
              <select
                aria-label="关联台账"
                value={kind}
                onChange={(e) => {
                  setKind(e.target.value as Kind | '');
                  setProject(null);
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
              <TodoProjectPicker key={kind} kind={kind} subjects={subjects} project={project}
                onSelect={(item) => {
                  setProject(item);
                  setError('');
                }}
              />
            )}
          </fieldset>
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
