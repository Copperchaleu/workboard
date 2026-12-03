import { useEffect, useState, type ReactNode } from 'react';
import { api, localDate, msg, Notice, type ID, type Kind } from './shared';
import type { Todo } from './TodoEditor';

export default function ProjectTodos({ id, kind, revision, children }: {
  id: ID;
  kind: Kind;
  revision: number;
  children: ReactNode;
}) {
  const [items, setItems] = useState<Todo[] | null>(null);
  const [error, setError] = useState('');
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const query = new URLSearchParams({ kind, record_id: String(id) });
    setError('');
    api<Todo[]>('/todos?' + query, { signal: controller.signal })
      .then((data) => {
        if (!controller.signal.aborted) setItems(data);
      })
      .catch((err) => {
        if (!controller.signal.aborted) setError(msg(err));
      });
    return () => controller.abort();
  }, [id, kind, revision, retry]);

  const today = localDate();
  return (
    <section className="project-panel project-todos-panel" aria-label="关联待办">
      <div className="project-panel-heading">
        <h2>关联待办 {items && <small>{items.length} 项</small>}</h2>
        {children}
      </div>
      {error && (
        <Notice>
          {error}{' '}
          <button type="button" className="text-btn" onClick={() => setRetry((value) => value + 1)}>重试</button>
        </Notice>
      )}
      {items?.length ? (
        <ul className="project-todos-list" tabIndex={0} aria-label="关联待办列表">
          {items.map((todo) => {
            const overdue = !todo.done && todo.due_date && todo.due_date < today;
            return (
              <li key={todo.id}>
                <div className="project-todo-copy">
                  <strong>{todo.title}</strong>
                  {todo.note && <p>{todo.note}</p>}
                </div>
                <div className="project-todo-meta">
                  <span className={'todo-due' + (overdue ? ' overdue' : '')}>
                    {todo.due_date ? (
                      <>
                        <time dateTime={todo.due_date}>{todo.due_date}</time>
                        {overdue && <small>已逾期</small>}
                      </>
                    ) : '无截止日期'}
                  </span>
                  <span className={'todo-state' + (todo.done ? ' finished' : '')}>
                    {todo.done ? '已完成' : '未完成'}
                  </span>
                </div>
              </li>
            );
          })}
        </ul>
      ) : !error && (
        <p className="project-todos-message" role="status">
          {items ? '该项目暂无关联待办。' : '正在读取关联待办…'}
        </p>
      )}
    </section>
  );
}
