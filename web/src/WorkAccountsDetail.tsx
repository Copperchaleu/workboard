import { useEffect, useRef, useState, type ReactNode } from 'react';
import ContactDial from './ContactDial';
import { api, Icon, Modal, msg, Notice } from './shared';
import { accountRoot, assignedOption, channelLabels, optionKinds, optionLabels, secretLabels, statuses, websiteHref,
  type AccountOptions, type AccountPath, type SecretField, type WorkAccount } from './work-account-types';

function Info({ label, children }: { label: string; children: ReactNode }) {
  return <div><dt>{label}</dt><dd>{children}</dd></div>;
}

function Secret({ accountId, path, field, token }: { accountId: number; path: AccountPath; field: SecretField; token: string }) {
  const [value, setValue] = useState<string | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), []);
  const present = field === 'password' ? path.has_password : path.has_pin;
  const name = secretLabels[field];
  async function toggle() {
    if (value !== null) { setValue(null); return; }
    if (pending.current || !present) return;
    const controller = new AbortController();
    pending.current = controller; setBusy(true); setError('');
    try {
      const result = await api<{ value: string }>(`${accountRoot}/${accountId}/reveal`, {
        method: 'POST', data: { path_id: path.id, field }, token, signal: controller.signal,
      });
      if (!controller.signal.aborted) setValue(result.value);
    } catch (err) { if (!controller.signal.aborted) setError(msg(err)); }
    finally { pending.current = null; if (!controller.signal.aborted) setBusy(false); }
  }
  return <Info label={name}>{present ? <>
    <span className="wa-secret"><code>{value ?? '••••••••'}</code>
      <button type="button" className="icon-btn" aria-label={(value === null ? '显示' : '隐藏') + name}
        aria-pressed={value !== null} disabled={busy} onClick={() => void toggle()}><Icon name={value === null ? 'eye' : 'eyeOff'} size={18} /></button>
    </span><Notice>{error}</Notice></> : '未填写'}</Info>;
}

function Contact({ label, value }: { label: string; value: string }) {
  return <Info label={label}><span className="wa-contact">{value}<ContactDial label={label} value={value} /></span></Info>;
}

export default function WorkAccountsDetail({ account, options, token, close, edit, remove }: {
  account: WorkAccount; options: AccountOptions; token: string; close: () => void; edit: () => void; remove: () => void;
}) {
  const platform = assignedOption(account, options, 'platform');
  const website = websiteHref(platform?.website);
  return <Modal wide title={account.title} className="wa-dialog" onClose={close}>
    <div className="modal-body">
      <dl className="wa-details-grid">
        {optionKinds.map(kind => <Info label={optionLabels[kind]} key={kind}>{assignedOption(account, options, kind)?.name || '未指定'}</Info>)}
        <Info label="核验状态">{statuses[account.status]}</Info>
        {platform?.website && <Info label="网站入口">{website ? <a href={website} target="_blank" rel="noopener noreferrer" className="wa-website">{platform.website}<Icon name="open" size={14} /></a> : platform.website}</Info>}
        {platform?.mobile_entry && <Info label="移动端入口">{platform.mobile_entry}</Info>}
        {account.purpose && <Info label="用途">{account.purpose}</Info>}
        {account.contact_name && <Info label="经办人">{account.contact_name}</Info>}
        {account.contact_info && <Contact label="联系方式" value={account.contact_info} />}
        {account.notes && <Info label="备注">{account.notes}</Info>}
      </dl>
      <h3 className="wa-path-heading">办理路径</h3>
      {account.paths.length === 0 && <p className="wa-empty">尚未登记办理路径。</p>}
      {account.paths.map((path, index) => <section key={path.id} className="wa-path-detail" aria-label={`办理路径 ${index + 1}`}>
        <h4>{channelLabels[path.channel]}{path.agent_name && ' · ' + path.agent_name}</h4>
        <dl className="wa-details-grid">
          {path.identity && <Info label="登录身份">{path.identity}</Info>}
          {path.method && <Info label="登录方式">{path.method}</Info>}
          {path.username && <Info label="账号">{path.username}</Info>}
          {(path.has_password || path.has_pin || path.username) && <>
            <Secret accountId={account.id} path={path} field="password" token={token} />
            <Secret accountId={account.id} path={path} field="pin" token={token} />
          </>}
          {path.contact_name && <Info label={path.channel === 'agent' ? '代理联系人' : '路径联系人'}>{path.contact_name}</Info>}
          {path.contact_info && <Contact label={path.channel === 'agent' ? '代理联系方式' : '路径联系方式'} value={path.contact_info} />}
          {path.notes && <Info label={path.channel === 'agent' ? '合作备注' : '路径备注'}>{path.notes}</Info>}
        </dl>
      </section>)}
    </div>
    <div className="modal-footer"><button className="text-btn delete-link wa-delete" onClick={remove}>删除账号</button>
      <button className="btn" onClick={edit}><Icon name="edit" size={16} />编辑账号</button></div>
  </Modal>;
}
