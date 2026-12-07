import { useCallback, useEffect, useRef, useState } from 'react';
import { api, Icon, Modal, msg, Notice } from './shared';
import WorkAccountsDetail from './WorkAccountsDetail';
import WorkAccountsEditor from './WorkAccountsEditor';
import WorkAccountsOptions from './WorkAccountsOptions';
import { accountRoot, assignedOption, channelLabels, optionKinds, optionLabels, statuses, websiteHref, type AccountOptions,
  type AccountsData, type WorkAccount } from './work-account-types';
import './work-accounts.css';

type Dialog = { mode: 'new' | 'options' } | { mode: 'view' | 'edit' | 'delete'; id: number };
const cleared = { subject: '', platform: '', category: '', status: '', q: '' };

function matches(account: WorkAccount, options: AccountOptions, filters: typeof cleared) {
  if (filters.status && filters.status !== account.status) return false;
  if (optionKinds.some(kind => filters[kind] && String(account[`${kind}_id`] ?? 'none') !== filters[kind])) return false;
  const query = filters.q.trim().toLocaleLowerCase();
  if (!query) return true;
  const words = [account.title, account.purpose, account.contact_name, account.contact_info, account.notes, statuses[account.status],
    ...optionKinds.map(kind => assignedOption(account, options, kind)?.name),
    assignedOption(account, options, 'platform')?.mobile_entry,
    ...account.paths.flatMap(path => [channelLabels[path.channel], path.identity, path.method, path.username,
      path.agent_name, path.contact_name, path.contact_info, path.notes])];
  return words.some(word => word?.toLocaleLowerCase().includes(query));
}

function Accounts({ token }: { token: string }) {
  const [data, setData] = useState<AccountsData | null>(null);
  const [filters, setFilters] = useState(cleared);
  const [dialog, setDialog] = useState<Dialog | null>(null);
  const [error, setError] = useState('');
  const [mutationError, setMutationError] = useState('');
  const [deleting, setDeleting] = useState(false);
  const deletion = useRef(false);
  const loading = useRef<AbortController | null>(null);
  const refresh = useCallback(async () => {
    loading.current?.abort();
    const controller = new AbortController();
    loading.current = controller; setError('');
    try {
      const list = await api<AccountsData>(accountRoot, { token, signal: controller.signal });
      if (!controller.signal.aborted) {
        setData(list);
        setFilters(old => {
          const next = { ...old };
          for (const kind of optionKinds) {
            if (next[kind] && next[kind] !== 'none' && !list.options[kind].some(o => String(o.id) === next[kind])) next[kind] = '';
          }
          return next;
        });
      }
    } catch (err) {
      if (!controller.signal.aborted) { setError(msg(err)); throw err; }
    }
  }, [token]);
  useEffect(() => {
    void refresh().catch(() => {});
    return () => loading.current?.abort();
  }, [refresh]);
  function open(next: Dialog | null) { setMutationError(''); setDialog(next); }
  const account = dialog && 'id' in dialog ? data?.accounts.find(item => item.id === dialog.id) : undefined;
  function save(value: WorkAccount) {
    setData(previous => previous && { ...previous, accounts: [value, ...previous.accounts.filter(a => a.id !== value.id)] });
    open({ mode: 'view', id: value.id });
  }
  async function remove(item: WorkAccount) {
    if (deletion.current) return;
    deletion.current = true; setDeleting(true); setMutationError('');
    try {
      await api(`${accountRoot}/${item.id}`, { method: 'DELETE', token });
      setData(previous => previous && { ...previous, accounts: previous.accounts.filter(a => a.id !== item.id) });
      open(null);
    } catch (err) { setMutationError(msg(err)); }
    finally { deletion.current = false; setDeleting(false); }
  }
  const filtered = data?.accounts.filter(account => matches(account, data.options, filters)) ?? [];
  const hasFilters = Object.values(filters).some(Boolean);
  return <section className="wa-page" aria-label="工作账号">
    <header className="page-heading"><h1>工作账号</h1><button className="btn" disabled={!data} onClick={() => open({ mode: 'options' })}>
      <Icon name="settings" size={17} />选项管理</button></header>
    <section className="ledger wa-ledger" aria-label="账号列表">
      <div className="ledger-title"><div className="wa-list-heading"><h2>账号列表</h2>{data && <span>{filtered.length} 项</span>}</div>
        <button className="btn primary" disabled={!data} onClick={() => open({ mode: 'new' })}><Icon name="plus" size={16} />新增账号</button></div>
      <div className="wa-filters"><div className="searchbox"><Icon name="search" size={17} /><input type="search" aria-label="搜索工作账号" placeholder="搜索事项、用途或联系人"
        value={filters.q} onChange={e => setFilters({ ...filters, q: e.target.value })} /></div>
        <div className="wa-filter-selects">{optionKinds.map(kind => <select key={kind} aria-label={`按${optionLabels[kind]}筛选`} value={filters[kind]}
          onChange={e => setFilters({ ...filters, [kind]: e.target.value })}>
          <option value="">全部{optionLabels[kind]}</option><option value="none">未指定{optionLabels[kind]}</option>
          {data?.options[kind].map(o => <option key={o.id} value={o.id}>{o.name}</option>)}
        </select>)}
        <select aria-label="按状态筛选" value={filters.status} onChange={e => setFilters({ ...filters, status: e.target.value })}>
          <option value="">全部状态</option>{Object.entries(statuses).map(([key, label]) => <option value={key} key={key}>{label}</option>)}
        </select>{hasFilters && <button className="text-btn" onClick={() => setFilters(cleared)}>清空筛选</button>}</div>
      </div>
      {error && <div className="wa-load-error"><Notice>{error} <button className="text-btn" onClick={() => void refresh().catch(() => {})}>重新读取</button></Notice></div>}
      {data && filtered.length > 0 ? <>
        <div className="wa-list-labels" aria-hidden="true"><span>事项名称</span><span>主体</span><span>平台 / 分类</span><span>办理渠道</span><span>核验状态</span></div>
        <ul className="wa-accounts-list">{filtered.map(row => {
          const platform = assignedOption(row, data.options, 'platform');
          const website = websiteHref(platform?.website);
          const category = assignedOption(row, data.options, 'category')?.name;
          const channels = Array.from(new Set(row.paths.map(p => channelLabels[p.channel]))).join('、');
          return <li key={row.id} data-work-account-id={row.id}>
            <div className="wa-record-title"><button className="text-btn" onClick={() => open({ mode: 'view', id: row.id })}>{row.title}</button>
              {row.purpose && <small>{row.purpose}</small>}</div>
            <div data-label="主体">{assignedOption(row, data.options, 'subject')?.name ?? '未指定'}</div>
            <div data-label="平台 / 分类">
              {website && platform ? <a className="wa-website" href={website} target="_blank" rel="noopener noreferrer"
                aria-label={'打开网站（' + platform.name + '）'}>{platform.name}<Icon name="open" size={14} /></a> : platform?.name}
              {platform && category && ' / '}{category}{!platform && !category && '未指定'}
            </div>
            <div data-label="办理渠道">{channels || '未登记'}</div>
            <div className="wa-record-status" data-label="核验状态"><span data-status={row.status}>{statuses[row.status]}</span></div>
          </li>;
        })}</ul>
      </> : !error && <div className="wa-list-empty">{!data ? <p role="status">正在读取工作账号…</p> : <>
        <span className="wa-empty-icon"><Icon name={hasFilters ? 'search' : 'layers'} size={25} /></span>
        <h3>{hasFilters ? '没有匹配的账号' : '暂无工作账号'}</h3>
        {hasFilters && <button className="text-btn" onClick={() => setFilters(cleared)}>清空筛选</button>}
      </>}</div>}
    </section>
    {dialog?.mode === 'options' && data && <WorkAccountsOptions token={token} data={data} refresh={refresh} close={() => open(null)} />}
    {dialog?.mode === 'view' && account && data && <WorkAccountsDetail key={account.id} account={account} options={data.options} token={token}
      close={() => open(null)} edit={() => open({ mode: 'edit', id: account.id })} remove={() => open({ mode: 'delete', id: account.id })} />}
    {(dialog?.mode === 'new' || (dialog?.mode === 'edit' && account)) && data && <WorkAccountsEditor key={account?.id ?? 'new'}
      token={token} account={account} options={data.options} saved={save} close={() => open(account ? { mode: 'view', id: account.id } : null)} />}
    {dialog?.mode === 'delete' && account && <Modal title="删除账号" onClose={() => open({ mode: 'view', id: account.id })} locked={deleting}>
      <div className="modal-body">确认删除“{account.title}”及其全部办理路径和凭据？<Notice>{mutationError}</Notice></div>
      <div className="modal-footer"><button className="btn" disabled={deleting} onClick={() => open({ mode: 'view', id: account.id })}>取消</button>
        <button className="btn wa-danger" disabled={deleting} onClick={() => void remove(account)}>确认删除</button></div>
    </Modal>}
  </section>;
}

export default function WorkAccountsPage({ token }: { token: string }) { return <Accounts key={token} token={token} />; }
