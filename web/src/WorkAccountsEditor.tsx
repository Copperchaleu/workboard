import { useRef, useState, type FormEvent } from 'react';
import { api, Field, Icon, Modal, msg, Notice } from './shared';
import {
  accountRoot, channelLabels, optionKinds, optionLabels, secretLabels, statuses,
  type AccountOptions, type AccountPath, type AccountStatus, type SecretField, type WorkAccount,
} from './work-account-types';

type PathDraft = AccountPath & Partial<Record<SecretField, string>>;
const freshPath = (): PathDraft => ({
  id: crypto.randomUUID(), channel: 'self', identity: '', method: '', username: '', agent_name: '',
  contact_name: '', contact_info: '', notes: '', has_password: false, has_pin: false,
});

function SecretInput({ field, path, set }: {
  field: SecretField; path: PathDraft; set: (change: Partial<PathDraft>) => void;
}) {
  const label = secretLabels[field];
  const stored = field === 'password' ? path.has_password : path.has_pin;
  const clearing = stored && path[field] === '';
  return <div className="wa-secret-input">
    <Field label={label}>
      <input type="password" autoComplete="new-password" spellCheck={false} disabled={clearing}
        value={path[field] ?? ''} placeholder={stored ? '已保存，留空保留原值' : ''}
        onChange={e => set({ [field]: e.target.value || undefined })} />
    </Field>
    {stored && <label className="wa-check"><input type="checkbox" checked={clearing}
      onChange={e => set({ [field]: e.target.checked ? '' : undefined })} />清除已存{label}</label>}
  </div>;
}

function PathFields({ path, index, change, remove }: {
  path: PathDraft; index: number; change: (value: Partial<PathDraft>) => void; remove: () => void;
}) {
  return <fieldset className="wa-path-editor">
    <legend>办理路径 {index + 1}</legend>
    <div className="field-grid">
      <Field label="办理渠道"><select value={path.channel} onChange={e => change({ channel: e.target.value as AccountPath['channel'] })}>
        <option value="self">{channelLabels.self}</option><option value="agent">{channelLabels.agent}</option>
      </select></Field>
      {(path.channel === 'agent' || path.agent_name) && <Field label="代理机构"><input value={path.agent_name} onChange={e => change({ agent_name: e.target.value })} /></Field>}
      <Field label="登录身份"><input list="wa-identities" value={path.identity} onChange={e => change({ identity: e.target.value })} /></Field>
      <Field label="登录方式"><input list="wa-methods" value={path.method} onChange={e => change({ method: e.target.value })} /></Field>
      <Field label="账号"><input autoComplete="off" spellCheck={false} value={path.username} onChange={e => change({ username: e.target.value })} /></Field>
      <SecretInput field="password" path={path} set={change} /><SecretInput field="pin" path={path} set={change} />
      <Field label={path.channel === 'agent' ? '代理联系人' : '路径联系人'}><input value={path.contact_name} onChange={e => change({ contact_name: e.target.value })} /></Field>
      <Field label={path.channel === 'agent' ? '代理联系方式' : '路径联系方式'}><input value={path.contact_info} onChange={e => change({ contact_info: e.target.value })} /></Field>
      <Field full label={path.channel === 'agent' ? '合作备注' : '路径备注'}><textarea rows={2} value={path.notes} onChange={e => change({ notes: e.target.value })} /></Field>
    </div>
    <button type="button" className="text-btn delete-link" onClick={remove}>移除这条路径</button>
  </fieldset>;
}

export default function WorkAccountsEditor({ account, options, token, close, saved }: {
  account?: WorkAccount; options: AccountOptions; token: string; close: () => void; saved: (value: WorkAccount) => void;
}) {
  const [base, setBase] = useState(() => ({ title: account?.title ?? '', subject_id: account?.subject_id ?? null,
    platform_id: account?.platform_id ?? null, category_id: account?.category_id ?? null, purpose: account?.purpose ?? '',
    contact_name: account?.contact_name ?? '', contact_info: account?.contact_info ?? '', notes: account?.notes ?? '',
    status: account?.status ?? 'incomplete' as AccountStatus }));
  const [paths, setPaths] = useState<PathDraft[]>(() => account ? account.paths.map(p => ({ ...p })) : [freshPath()]);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const locked = useRef(false);
  async function submit(e: FormEvent) {
    e.preventDefault();
    if (locked.current) return;
    locked.current = true; setBusy(true); setError('');
    try {
      const existing = new Set(account?.paths.map(p => p.id));
      const registered = paths.filter(p => existing.has(p.id) || p.channel === 'agent' || p.password || p.pin ||
        [p.identity, p.method, p.username, p.agent_name, p.contact_name, p.contact_info, p.notes].some(text => text.trim()));
      const payload = { ...base, paths: registered.map(({ has_password, has_pin, ...path }) => path) };
      const value = await api<WorkAccount>(account ? `${accountRoot}/${account.id}` : accountRoot, {
        method: account ? 'PUT' : 'POST', token, data: payload,
      });
      saved(value);
    } catch (err) { setError(msg(err)); }
    finally { locked.current = false; setBusy(false); }
  }
  return <Modal wide className="wa-dialog" title={account ? '编辑账号' : '新增账号'} onClose={close} locked={busy}>
    <form autoComplete="off" onSubmit={submit}>
      <div className="modal-body wa-editor-body"><fieldset className="wa-fields" disabled={busy}>
        <div className="field-grid">
          <Field full label="事项名称"><input required value={base.title} onChange={e => setBase({ ...base, title: e.target.value })} /></Field>
          {optionKinds.map(kind => <Field key={kind} label={optionLabels[kind]}><select value={base[`${kind}_id`] ?? ''}
            onChange={e => setBase({ ...base, [`${kind}_id`]: e.target.value ? Number(e.target.value) : null })}>
            <option value="">未指定</option>{options[kind].map(o => <option key={o.id} value={o.id}>{o.name}</option>)}
          </select></Field>)}
          <Field label="核验状态"><select value={base.status} onChange={e => setBase({ ...base, status: e.target.value as AccountStatus })}>
            {Object.entries(statuses).map(([key, name]) => <option key={key} value={key}>{name}</option>)}
          </select></Field>
          <Field full label="用途"><textarea rows={2} value={base.purpose} onChange={e => setBase({ ...base, purpose: e.target.value })} /></Field>
          <Field label="经办人"><input value={base.contact_name} onChange={e => setBase({ ...base, contact_name: e.target.value })} /></Field>
          <Field label="联系方式"><input value={base.contact_info} onChange={e => setBase({ ...base, contact_info: e.target.value })} /></Field>
          <Field full label="备注"><textarea rows={2} value={base.notes} onChange={e => setBase({ ...base, notes: e.target.value })} /></Field>
        </div>
        <div className="wa-path-heading"><h3>办理路径</h3><button className="btn small" type="button" onClick={() => setPaths([...paths, freshPath()])}><Icon name="plus" size={15} />添加办理路径</button></div>
        <datalist id="wa-identities"><option value="法人" /><option value="自然人" /></datalist>
        <datalist id="wa-methods"><option value="账号密码" /><option value="电子营业执照" /><option value="手机号注册" /></datalist>
        {paths.map((path, index) => <PathFields key={path.id} path={path} index={index}
          change={change => setPaths(current => current.map(p => p.id === path.id ? { ...p, ...change } : p))}
          remove={() => setPaths(current => current.filter(p => p.id !== path.id))} />)}
      </fieldset></div>
      <div className="modal-footer"><Notice>{error}</Notice><button type="button" disabled={busy} className="btn" onClick={close}>取消</button>
        <button className="btn primary" disabled={busy || !base.title.trim()}>{busy ? '保存中…' : '保存账号'}</button></div>
    </form>
  </Modal>;
}
