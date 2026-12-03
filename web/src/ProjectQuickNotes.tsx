import { useEffect, useState } from 'react';
import { api, msg, Notice, type ID } from './shared';
import type { QuickNotePage } from './QuickNotes';

type Result = { page: number; data: QuickNotePage } | { page: number; error: string };

export default function ProjectQuickNotes({ id }: { id: ID }) {
  const [page, setPage] = useState(1);
  const [retry, setRetry] = useState(0);
  const [response, setResponse] = useState<Result | null>(null);
  const current = response?.page === page ? response : null;
  const data = current && 'data' in current ? current.data : null;

  useEffect(() => {
    const controller = new AbortController();
    const query = new URLSearchParams({ record_id: String(id), page: String(page) });
    api<QuickNotePage>('/quick-notes?' + query, { signal: controller.signal })
      .then((data) => {
        if (!controller.signal.aborted) setResponse({ page, data });
      })
      .catch((error) => {
        if (!controller.signal.aborted) setResponse({ page, error: msg(error) });
      });
    return () => controller.abort();
  }, [id, page, retry]);

  return (
    <section className="project-panel project-timeline-panel project-quick-notes-panel" aria-label="项目时间线">
      <h2>进展时间线</h2>
      {!current && <p className="hint" role="status">正在读取沟通记录…</p>}
      {current && 'error' in current && (
        <Notice>
          {current.error}{' '}
          <button type="button" className="text-btn" onClick={() => {
            setResponse(null);
            setRetry((value) => value + 1);
          }}>重试</button>
        </Notice>
      )}
      {data && (data.items.length ? (
        <ol className="timeline-list" tabIndex={0} aria-label="沟通记录列表">
          {data.items.map((item) => (
            <li key={item.id}>
              <div className="timeline-head"><time dateTime={item.event_date}>{item.event_date}</time></div>
              <p className="timeline-note">{item.note}</p>
            </li>
          ))}
        </ol>
      ) : (
        <p className="hint" role="status">{page === 1 ? '该项目暂无沟通记录。' : '本页暂无沟通记录。'}</p>
      ))}
      {(page > 1 || data?.has_more) && (
        <nav className="pagination" aria-label="沟通记录分页">
          <button type="button" disabled={page === 1} onClick={() => setPage(page - 1)}>上一页</button>
          <span>第 {page} 页</span>
          <button type="button" disabled={!data?.has_more} onClick={() => setPage(page + 1)}>下一页</button>
        </nav>
      )}
    </section>
  );
}
