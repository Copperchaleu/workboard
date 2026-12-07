import { useEffect, useState } from 'react';
import { api, Field, msg, Notice, type Kind } from './shared';

export interface TodoProject {
  id: number;
  kind: Kind;
  title: string;
  subject: string;
  contract_number: string;
  company: string;
}

export function projectLabel(project: TodoProject) {
  return [
    project.subject || '主体待补录',
    project.company || '对方名称待补录',
    project.title || '未命名项目',
    project.contract_number || '编号待补录',
  ].join('-');
}

interface Props {
  kind: Kind;
  subjects: string[];
  project: TodoProject | null;
  onSelect: (project: TodoProject) => void;
}
interface ProjectPage {
  items: TodoProject[];
  has_more: boolean;
}
type SearchResult = {
  query: string;
  page: ProjectPage;
} | {
  query: string;
  error: string;
};

function ProjectSearch({ kind, subjects, project, onSelect, itemName }: Props & { itemName: string }) {
  const [keyword, setKeyword] = useState('');
  const [subject, setSubject] = useState('');
  const [page, setPage] = useState(1);
  const [response, setResponse] = useState<SearchResult | null>(null);
  const [retry, setRetry] = useState(0);
  const term = keyword.trim();
  const hasFilters = Boolean(term || subject);
  const params = new URLSearchParams({ kind, q: term, page: String(page) });
  if (subject === 'unassigned') params.set('no_subject', 'true');
  if (subject.startsWith('name:')) params.set('subject', subject.slice('name:'.length));
  const query = params.toString();
  const result = response?.query === query ? response : null;
  const matches = result && 'page' in result ? result.page : null;

  useEffect(() => {
    const controller = new AbortController();
    const timer = setTimeout(() => {
      api<ProjectPage>('/todos/projects?' + query, { signal: controller.signal })
        .then((data) => {
          if (!controller.signal.aborted) setResponse({ query, page: data });
        })
        .catch((error) => {
          if (!controller.signal.aborted) setResponse({ query, error: msg(error) });
        });
    }, 180);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [query, retry]);

  function clearFilters() {
    setKeyword('');
    setSubject('');
    setPage(1);
  }

  return (
    <>
      <div className="todo-project-filters">
        <Field label={'搜索' + itemName}>
          <input
            type="search"
            value={keyword}
            maxLength={200}
            placeholder="主体、对方名称、项目名称或编号"
            onChange={(event) => {
              setKeyword(event.target.value);
              setPage(1);
            }}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && !event.nativeEvent.isComposing) event.preventDefault();
            }}
          />
        </Field>
        <Field label="按主体筛选">
          <select value={subject} onChange={(event) => {
            setSubject(event.target.value);
            setPage(1);
          }}>
            <option value="">全部主体</option>
            {subjects.map((name) => <option key={name} value={'name:' + name}>{name}</option>)}
            <option value="unassigned">主体待补录</option>
          </select>
        </Field>
      </div>
      <div className="todo-project-search-results" aria-busy={!result}>
        {!result && <p className="hint" role="status">正在搜索{itemName}…</p>}
        {result && 'error' in result && (
          <Notice>
            {result.error}{' '}
            <button type="button" className="text-btn" onClick={() => {
              setResponse(null);
              setRetry((value) => value + 1);
            }}>重试</button>
          </Notice>
        )}
        {matches && (matches.items.length ? (
          <ul className="todo-project-results" aria-label={itemName + '搜索结果'} key={query}>
            {matches.items.map((item) => (
              <li key={item.id}>
                <button type="button" aria-pressed={item.id === project?.id} onClick={() => onSelect(item)}>
                  {projectLabel(item)}
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <p className="hint" role="status">
            {hasFilters ? '没有匹配的' + itemName + '。' : itemName === '项目' ? '该台账暂无项目。' : '暂无该类型的台账记录。'}
            {hasFilters && (
              <button className="text-btn" type="button" onClick={clearFilters}>清除筛选</button>
            )}
          </p>
        ))}
        {(page > 1 || matches?.has_more) && (
          <div className="pagination todo-project-pagination" aria-label={itemName + '搜索分页'}>
            <button type="button" disabled={page === 1 || !result} onClick={() => setPage(page - 1)}>上一页</button>
            <span>第 {page} 页</span>
            <button type="button" disabled={!matches?.has_more} onClick={() => setPage(page + 1)}>下一页</button>
          </div>
        )}
      </div>
    </>
  );
}

export default function TodoProjectPicker({ collapseOnSelect = false, itemName = '项目', ...props }: Props & {
  collapseOnSelect?: boolean;
  itemName?: '项目' | '台账';
}) {
  const [searching, setSearching] = useState(!props.project);
  return (
    <section className="todo-project-picker" aria-label={'关联' + itemName}>
      {props.project && (
        <div className="todo-project-selected">
          <div>
            <small>已选{itemName}</small>
            <strong>{projectLabel(props.project)}</strong>
          </div>
          <button type="button" className="text-btn" aria-expanded={searching} onClick={() => setSearching(!searching)}>
            {searching ? '收起搜索' : '更换' + itemName}
          </button>
        </div>
      )}
      {searching && <ProjectSearch {...props} itemName={itemName} onSelect={(project) => {
        props.onSelect(project);
        if (collapseOnSelect) setSearching(false);
      }} />}
    </section>
  );
}
