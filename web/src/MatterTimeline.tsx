import { useRef, useState, type FormEvent } from 'react';
import {
  api,
  Field,
  Icon,
  localDate,
  msg,
  Notice,
  type Entry,
  type ID,
  type MatterEvent,
} from './shared';
import './matter.css';

function eventDraft(row?: MatterEvent) {
  return {
    event_date: row?.event_date ?? localDate(),
    note: row?.note ?? '',
    payment: row?.payment ?? '',
    promise_date: row?.promise_date ?? '',
    add_to_todos: false,
  };
}
type Draft = ReturnType<typeof eventDraft>;
type Props = { entry: Entry; token: string; onUpdate: (entry: Entry) => void };

function EventForm({
  entry,
  token,
  row,
  complete,
  cancel,
}: Omit<Props, 'onUpdate'> & {
  row?: MatterEvent;
  complete: (entry: Entry, addedTodo: boolean) => void;
  cancel: () => void;
}) {
  const [draft, setDraft] = useState<Draft>(() => eventDraft(row));
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const locked = useRef(false),
    request = useRef(crypto.randomUUID());
  const collection = entry.kind === 'collection';
  const update = (patch: Partial<Draft>) => {
    setDraft((prev) => ({ ...prev, ...patch }));
    setError('');
    request.current = crypto.randomUUID();
  };
  const ready = Boolean(
    draft.event_date && (draft.note.trim() || draft.payment.trim() || (collection && draft.promise_date)),
  );
  async function save(event: FormEvent) {
    event.preventDefault();
    if (locked.current || !ready) return;
    locked.current = true;
    setBusy(true);
    setError('');
    const data = {
      event_date: draft.event_date,
      note: draft.note.trim(),
      payment: draft.payment.trim() || null,
      ...(collection ? { promise_date: draft.promise_date || null } : {}),
      ...(collection && !row ? { add_to_todos: draft.add_to_todos } : {}),
      ...(row ? {} : { request_id: request.current }),
    };
    try {
      const saved = await api<Entry>('/records/' + entry.id + '/events' + (row ? '/' + row.id : ''), {
        method: row ? 'PUT' : 'POST',
        token,
        data,
      });
      complete(saved, collection && !row && draft.add_to_todos);
    } catch (err) {
      setError(msg(err));
    } finally {
      locked.current = false;
      setBusy(false);
    }
  }
  return (
    <form className="event-form" onSubmit={save}>
      <h4>{row ? '编辑进展' : '新增进展'}</h4>
      <fieldset className="field-grid entry-fields" disabled={busy}>
        <Field label="进展日期">
          <input
            type="date"
            required
            value={draft.event_date}
            onChange={(e) => update({ event_date: e.target.value })}
          />
        </Field>
        <Field label="本次回款（万元）" optional>
          <input
            inputMode="decimal"
            value={draft.payment}
            placeholder="如 3.5"
            onChange={(e) => update({ payment: e.target.value })}
          />
        </Field>
        {collection && (
          <>
            <Field label="客户承诺日期" optional>
              <input
                type="date"
                aria-label="客户承诺日期"
                value={draft.promise_date}
                onChange={(e) => {
                  const date = e.target.value;
                  update({ promise_date: date, add_to_todos: Boolean(date) && draft.add_to_todos });
                }}
              />
            </Field>
            {!row && (
              <label className="checkbox">
                <input
                  type="checkbox"
                  disabled={!draft.promise_date}
                  checked={draft.add_to_todos}
                  onChange={(e) => update({ add_to_todos: e.target.checked })}
                />
                加入我的待办
              </label>
            )}
            {draft.add_to_todos && (
              <p className="hint promise-todo-hint">待办的截止日期为客户承诺日期，备注取自本次进展记录。</p>
            )}
          </>
        )}
        <Field full label="进展记录" optional>
          <textarea
            rows={3}
            value={draft.note}
            onChange={(e) => update({ note: e.target.value })}
            placeholder="记录沟通结果、已完成事项或下一步安排"
          />
        </Field>
      </fieldset>
      <p className="hint">
        {collection
          ? '进展记录、本次回款和客户承诺日期至少填写一项。'
          : '进展记录和本次回款至少填写一项。'}
      </p>
      <Notice>{error}</Notice>
      <div className="matter-actions">
        <button type="button" className="btn small" disabled={busy} onClick={cancel}>
          取消
        </button>
        <button className="btn primary small" disabled={busy || !ready}>
          {busy ? '保存中…' : '保存进展'}
        </button>
      </div>
    </form>
  );
}
export default function MatterTimeline({ entry, token, onUpdate }: Props) {
  const [edit, setEdit] = useState<MatterEvent | 'new' | null>(null);
  const [confirm, setConfirm] = useState<ID | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [addedTodo, setAddedTodo] = useState(false);
  const locked = useRef(false);
  const events = entry.timeline ?? [];
  async function remove(id: ID) {
    if (locked.current || id !== confirm) return;
    locked.current = true;
    setBusy(true);
    setError('');
    try {
      onUpdate(await api<Entry>('/records/' + entry.id + '/events/' + id, { method: 'DELETE', token }));
      setConfirm(null);
    } catch (err) {
      setError(msg(err));
    } finally {
      locked.current = false;
      setBusy(false);
    }
  }
  return (
    <section className="matter-timeline" aria-label="项目进展时间线">
      <div className="matter-section-heading">
        <div>
          <h2>
            进展时间线 <small>{events.length}</small>
          </h2>
          <p className="hint">
            累计回款 <strong>{entry.recovered_amount ?? '0'}</strong> 万元
          </p>
        </div>
        {!edit && (
          <button
            className="btn small"
            disabled={busy}
            onClick={() => {
              setConfirm(null);
              setError('');
              setAddedTodo(false);
              setEdit('new');
            }}
          >
            <Icon name="plus" size={15} />
            新增进展
          </button>
        )}
      </div>
      {edit && (
        <EventForm
          key={edit === 'new' ? 'new' : edit.id}
          entry={entry}
          token={token}
          row={edit === 'new' ? undefined : edit}
          complete={(saved, added) => {
            onUpdate(saved);
            setAddedTodo(added);
            setEdit(null);
          }}
          cancel={() => setEdit(null)}
        />
      )}
      {addedTodo && <p className="hint timeline-saved" role="status">已加入我的待办</p>}
      <Notice>{error}</Notice>
      {!events.length && !edit && (
        <div className="matter-empty">
          <Icon name="clock" size={23} />
          <span>暂无进展记录。可按日期登记沟通或回款。</span>
        </div>
      )}
      <ol className="timeline-list">
        {events.map((item) => (
          <li key={item.id}>
            <div className="timeline-head">
              <time dateTime={item.event_date}>{item.event_date}</time>
              {item.payment && (
                <span className="payment-chip">回款 {item.payment} 万元</span>
              )}
              <div className="timeline-actions">
                <button
                  className="icon-btn"
                  title="编辑进展"
                  aria-label={'编辑 ' + item.event_date + ' 进展'}
                  disabled={!!edit || busy}
                  onClick={() => {
                    setConfirm(null);
                    setError('');
                    setAddedTodo(false);
                    setEdit(item);
                  }}
                >
                  <Icon name="edit" size={15} />
                </button>
                <button
                  className="text-btn danger-text"
                  disabled={!!edit || busy}
                  onClick={() => {
                    setError('');
                    setAddedTodo(false);
                    setConfirm(item.id);
                  }}
                >
                  删除
                </button>
              </div>
            </div>
            {item.note && <p className="timeline-note">{item.note}</p>}
            {entry.kind === 'collection' && item.promise_date && (
              <p className="timeline-promise">
                客户承诺日期 <time dateTime={item.promise_date}>{item.promise_date}</time>
              </p>
            )}
            {!item.note && !item.payment && !(entry.kind === 'collection' && item.promise_date) && (
              <p className="hint timeline-note">历史资料登记</p>
            )}
            {confirm === item.id && (
              <div className="confirm-event">
                <span>删除这条进展后，累计回款将同步更新。</span>
                <button className="btn small" disabled={busy} onClick={() => setConfirm(null)}>
                  取消
                </button>
                <button
                  className="btn small danger-btn"
                  disabled={busy}
                  onClick={() => remove(item.id)}
                >
                  确认删除
                </button>
              </div>
            )}
          </li>
        ))}
      </ol>
    </section>
  );
}
