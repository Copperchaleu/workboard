import { useRef, useState } from 'react';
import { api, Field, Icon, Modal, msg, Notice } from './shared';
import { accountRoot, optionKinds, optionLabels, type AccountOption, type AccountsData, type OptionKind } from './work-account-types';

type Editing = { mode: 'form' | 'delete'; option?: AccountOption };

export default function WorkAccountsOptions({ data, token, refresh, close }: {
  data: AccountsData; token: string; refresh: () => Promise<unknown>; close: () => void;
}) {
  const [kind, setKind] = useState<OptionKind>('subject');
  const [editing, setEditing] = useState<Editing | null>(null);
  const [name, setName] = useState('');
  const [website, setWebsite] = useState('');
  const [mobile, setMobile] = useState('');
  const [replacement, setReplacement] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const locked = useRef(false);
  const label = optionLabels[kind];
  const options = data.options[kind];
  const root = `${accountRoot}/options/${kind}`;
  function begin(mode: Editing['mode'], option?: AccountOption) {
    setEditing({ mode, option }); setName(option?.name ?? ''); setWebsite(option?.website ?? '');
    setMobile(option?.mobile_entry ?? ''); setReplacement(''); setError(''); setNotice('');
  }
  async function apply(operation: () => Promise<unknown>, confirmation: string) {
    if (locked.current) return;
    locked.current = true; setBusy(true); setError(''); setNotice('');
    try {
      await operation(); setEditing(null); setNotice(confirmation); await refresh();
    } catch (err) { setError(msg(err)); }
    finally { setBusy(false); locked.current = false; }
  }
  return <Modal title="选项管理" onClose={close} locked={busy} className="wa-dialog">
    <div className="modal-body">
      {editing === null ? <>
        <div className="wa-option-tabs" role="group" aria-label="选项类型">
          {optionKinds.map(key => <button type="button" className="btn small" key={key} aria-pressed={key === kind} disabled={busy}
            onClick={() => { setKind(key); setError(''); setNotice(''); }}>{optionLabels[key]}</button>)}
        </div>
        <div className="wa-option-actions"><button type="button" className="btn" disabled={busy} onClick={() => begin('form')}><Icon name="plus" size={16} />新增{label}</button>
          {kind === 'subject' && <button type="button" className="text-btn" disabled={busy}
            onClick={() => void apply(() => api(`${root}/import`, { method: 'POST', token }), '已导入工作台主体。')}>导入工作台主体</button>}
        </div>
        {options.length ? <ul className="wa-option-list">{options.map(option => <li key={option.id}>
          <div><strong>{option.name}</strong>{kind === 'platform' && (option.website || option.mobile_entry) && <small>{[option.website, option.mobile_entry].filter(Boolean).join(' · ')}</small>}</div>
          <div className="wa-actions"><button className="text-btn" disabled={busy} onClick={() => begin('form', option)}>编辑</button>
            <button className="text-btn delete-link" disabled={busy} onClick={() => begin('delete', option)}>删除</button></div>
        </li>)}</ul> : <p className="wa-empty">暂无{label}。</p>}
      </> : editing.mode === 'form' ? <form onSubmit={e => {
        e.preventDefault();
        const payload = kind === 'platform' ? { name, website, mobile_entry: mobile } : { name };
        void apply(() => api(editing.option ? `${root}/${editing.option.id}` : root, {
          method: editing.option ? 'PUT' : 'POST', token, data: payload,
        }), '选项已保存。');
      }}>
        <h3>{editing.option ? '编辑' : '新增'}{label}</h3>
        <fieldset className="wa-fields wa-stack" disabled={busy}>
          <Field label={label + '名称'}><input autoFocus required value={name} onChange={e => setName(e.target.value)} /></Field>
          {kind === 'platform' && <>
            <Field label="网站入口"><input type="url" placeholder="https://" value={website} onChange={e => setWebsite(e.target.value)} /></Field>
            <Field label="移动端入口"><input value={mobile} onChange={e => setMobile(e.target.value)} /></Field>
          </>}
        </fieldset>
        <div className="wa-form-actions"><button type="button" className="btn" disabled={busy} onClick={() => { setEditing(null); setError(''); }}>取消</button>
          <button className="btn primary" disabled={busy || !name.trim()}>保存选项</button></div>
      </form> : editing.option && <>
        <h3>删除{label}“{editing.option.name}”</h3>
        <p>{data.accounts.filter(a => a[`${kind}_id`] === editing.option!.id).length} 项工作账号使用此{label}。可选择替代项，或清空这些账号的{label}。</p>
        <Field label={'替代' + label}><select value={replacement} onChange={e => setReplacement(e.target.value)} disabled={busy}>
          <option value="">清空账号上的{label}</option>{options.filter(o => o.id !== editing.option?.id).map(o => <option value={o.id} key={o.id}>{o.name}</option>)}
        </select></Field>
        <div className="wa-form-actions"><button type="button" className="btn" disabled={busy} onClick={() => { setEditing(null); setError(''); }}>取消</button>
          <button type="button" className="btn danger" disabled={busy} onClick={() => void apply(() => api(
            `${root}/${editing.option!.id}` + (replacement ? `?replacement_id=${encodeURIComponent(replacement)}` : ''), { method: 'DELETE', token }), '选项已删除。')}>确认删除</button></div>
      </>}
      <Notice>{error}</Notice><Notice positive>{notice}</Notice>
    </div>
  </Modal>;
}
