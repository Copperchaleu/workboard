import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react';
import ContactDial from './ContactDial';
import { isPhoneContactField } from './contact-phone';
import type { ProjectRecordTarget } from './managed-projects';
import {
  api,
  ApiError,
  DateInput,
  Field,
  Icon,
  localDate,
  Modal,
  msg,
  type Entry,
  type Kind,
  type MatterRegistration,
} from './shared';
import { SubjectField } from './EntryForm';
import './entry-form.css';
import './matter.css';

interface Props {
  kind: 'collection' | 'litigation';
  entry?: Entry;
  managedRecord?: ProjectRecordTarget;
  token: string;
  subjects: string[];
  manageSubjects: () => void;
  attachments?: ReactNode;
  readingAttachments?: boolean;
  onSaving?: (saving: boolean) => void;
  onClose: () => void;
  onSave: (entry: Entry) => void;
}
export const priorityChoices = ['优先级1', '优先级2', '优先级3', '优先级4'];
const businessContactGroup = {
  title: '业务联系人',
  fields: [
    ['sales_name', '销售人员姓名'],
    ['sales_contact', '销售联系方式'],
  ],
} as const;
const clientContactGroup = {
  title: '客户联系人',
  fields: [
    ['client_name', '客户联系人'],
    ['client_contact', '客户联系方式'],
  ],
} as const;
const litigationContactGroup = {
  title: '诉讼仲裁联系人',
  fields: [
    ['court_name', '法院或仲裁机构'],
    ['court_contact_name', '机构对接人'],
    ['court_contact', '机构联系方式'],
  ],
} as const;
const contactGroup = {
  title: businessContactGroup.title,
  fields: [...businessContactGroup.fields, ...clientContactGroup.fields],
} as const;
const proceedingGroup = {
  title: '诉讼与仲裁信息',
  fields: [...litigationContactGroup.fields, ['hearing_date', '开庭或仲裁日期']],
} as const;

export function matterRegistrationGroups(kind: Kind, placement: 'form' | 'detail' = 'form') {
  if (placement === 'detail') {
    return kind === 'litigation' ? [businessContactGroup, clientContactGroup, litigationContactGroup]
      : [businessContactGroup, clientContactGroup];
  }
  return kind === 'litigation' ? [contactGroup, proceedingGroup] : [contactGroup];
}

export default function MatterForm({
  kind,
  entry,
  managedRecord,
  token,
  subjects,
  manageSubjects,
  attachments,
  readingAttachments,
  onSaving,
  onClose,
  onSave,
}: Props) {
  const legacySubject = Boolean(entry && !entry.subject?.trim());
  const legacyNumber = Boolean(entry && !entry.contract_number?.trim());
  const project = managedRecord?.project;
  const [data, setData] = useState({
    kind,
    subject: entry?.subject ?? project?.subject ?? '',
    contract_number: entry?.contract_number ?? project?.project_number ?? '',
    company: entry?.company ?? project?.company ?? '',
    title: entry?.title ?? project?.title ?? '',
    date: entry?.date ?? localDate(),
    amount: entry?.amount ?? '',
    progress: entry?.progress ?? '0',
    priority: entry?.priority ?? '优先级3',
  });
  const groups = matterRegistrationGroups(kind);
  const [registrationEdits, setRegistrationEdits] = useState<MatterRegistration>({});
  const [suffix, setSuffix] = useState(false);
  const [preview, setPreview] = useState<{ key: string; path: string; folder_name: string } | null>(
    null,
  );
  const [previewFailure, setPreviewFailure] = useState<{ key: string; message: string } | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const locked = useRef(false);
  const requestId = useRef(crypto.randomUUID());
  const payload = { ...data, amount: data.amount.trim() || null };
  const ready = Boolean(
    (data.subject ? subjects.includes(data.subject) : legacySubject) &&
    (legacyNumber || data.contract_number.trim()) &&
    data.title.trim() &&
    data.company.trim() &&
    data.date &&
    /^\d{1,3}$/.test(data.progress) &&
    Number(data.progress) <= 100,
  );
  const previewKey = JSON.stringify({
    ...payload,
    ...(entry ? { record_id: entry.id } : {}),
    ...(suffix ? { allow_suffix: true } : {}),
  });
  const previewError = previewFailure?.key === previewKey ? previewFailure.message : '';
  const canSave = ready && preview?.key === previewKey && !previewError;
  useEffect(() => {
    if (!ready) return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      api<{ folder_name: string; path: string }>('/preview', {
        data: JSON.parse(previewKey),
        token,
        signal: controller.signal,
      })
        .then((result) => {
          if (!controller.signal.aborted) {
            setPreviewFailure(null);
            setPreview({ ...result, key: previewKey });
          }
        })
        .catch((err) => {
          if (!controller.signal.aborted) setPreviewFailure({ key: previewKey, message: msg(err) });
        });
    }, 180);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [ready, previewKey, token]);
  function change(field: keyof typeof data, value: string) {
    setData((prev) => ({ ...prev, [field]: value }));
    setError('');
    setSuffix(false);
    requestId.current = crypto.randomUUID();
  }
  function changeRegistration(field: keyof MatterRegistration, value: string) {
    setRegistrationEdits((prev) => ({ ...prev, [field]: value }));
    setError('');
    requestId.current = crypto.randomUUID();
  }
  async function save(event: FormEvent) {
    event.preventDefault();
    if (locked.current || readingAttachments || !canSave) return;
    locked.current = true;
    onSaving?.(true);
    setBusy(true);
    setError('');
    try {
      const saved = await api<Entry>(entry ? '/records/' + entry.id : '/records', {
        method: entry ? 'PUT' : 'POST',
        token,
        data: {
          ...payload,
          ...registrationEdits,
          ...(entry ? {} : { request_id: requestId.current, allow_suffix: suffix }),
          ...(managedRecord && !entry ? { project_id: managedRecord.project.id } : {}),
        },
      });
      onSave(saved);
    } catch (err) {
      if (
        !entry &&
        err instanceof ApiError &&
        err.status === 409 &&
        /目录名称已存在，可选择添加序号/.test(err.message)
      )
        setSuffix(true);
      setError(msg(err));
    } finally {
      locked.current = false;
      onSaving?.(false);
      setBusy(false);
    }
  }
  const label = kind === 'litigation' ? '诉讼仲裁' : '法务催款';
  return (
    <Modal
      className="entry-dialog"
      title={(entry ? '编辑' : '新建') + label + '项目'}
      onClose={onClose}
      locked={busy}
    >
      <form className="entry-form" onSubmit={save}>
        <div className="modal-body">
          <fieldset className="field-grid entry-fields" disabled={busy}>
            <SubjectField
              subjects={subjects}
              value={data.subject}
              legacy={legacySubject}
              onChange={(subject) => change('subject', subject)}
              manageSubjects={manageSubjects}
            />
            <Field label="项目编号">
              <input
                required={!legacyNumber}
                value={data.contract_number}
                onChange={(e) => change('contract_number', e.target.value)}
              />
            </Field>
            <Field label="立项日期">
              <DateInput
                required
                value={data.date}
                onChange={(e) => change('date', e.target.value)}
              />
            </Field>
            <Field full label="项目名称">
              <input required value={data.title} onChange={(e) => change('title', e.target.value)} />
            </Field>
            <Field full label="客户名称">
              <input required value={data.company} onChange={(e) => change('company', e.target.value)} />
            </Field>
            <Field label="合同金额（万元）" optional>
              <input
                inputMode="decimal"
                value={data.amount}
                onChange={(e) => change('amount', e.target.value)}
                placeholder="如 12.8"
              />
            </Field>
            <Field label="紧急程度">
              <select value={data.priority} onChange={(e) => change('priority', e.target.value)}>
                {priorityChoices.map((value) => (
                  <option key={value}>{value}</option>
                ))}
              </select>
            </Field>
            <Field label="完成进度（%）">
              <input
                required
                type="number"
                min="0"
                max="100"
                step="1"
                value={data.progress}
                onChange={(e) => change('progress', e.target.value)}
              />
            </Field>
          </fieldset>
          {groups.map((group) => (
            <fieldset
              className="matter-registration-group entry-fields"
              key={group.title}
              disabled={busy}
            >
              <legend>{group.title}</legend>
              <div className="field-grid">
                {group.fields.map(([field, label]) => {
                  const Control = field === 'hearing_date' ? DateInput : 'input';
                  const value = registrationEdits[field] ?? entry?.[field] ?? '';
                  const input = (
                    <Field key={field} label={label} optional>
                      <Control
                        value={value}
                        onChange={(e) => changeRegistration(field, e.target.value)}
                      />
                    </Field>
                  );
                  return isPhoneContactField(field) ? (
                    <div className="contact-dial-field" key={field}>
                      {input}
                      <ContactDial label={label} value={value} />
                    </div>
                  ) : input;
                })}
              </div>
            </fieldset>
          ))}
          {attachments}
          <div className="path-preview entry-preview">
            <div className="section-label">
              <Icon name="folder" size={16} />
              {entry ? '目录更名预览' : '文件夹命名预览'}
              {ready && !canSave && !previewError && <span className="preview-status">更新中…</span>}
            </div>
            <div className="entry-preview-content" tabIndex={0} aria-label="文件夹预览内容">
              {entry && <div className="original-path">当前名称　{entry.folder_name}</div>}
              {previewError ? (
                <div role="alert" className="preview-error">
                  {previewError}
                </div>
              ) : ready && preview ? (
                <>
                  <div className="preview-name">{preview.folder_name}</div>
                  <div className="path">{preview.path}</div>
                </>
              ) : (
                <div className="preview-hint">
                  {ready ? '正在获取目录预览…' : '填写必填信息后显示文件夹名称。'}
                </div>
              )}
            </div>
          </div>
        </div>
        <div className="modal-footer entry-footer">
          {error && (
            <div role="alert" className="entry-feedback" tabIndex={0}>
              {error}
              {suffix ? ' 请核对带序号的目录预览后确认创建。' : ''}
            </div>
          )}
          <button className="btn" type="button" onClick={onClose} disabled={busy}>
            取消
          </button>
          <button className="btn primary" disabled={busy || readingAttachments || !canSave} type="submit">
            <Icon name="check" size={16} />
            {busy ? '保存中…' : entry ? '保存修改' : suffix ? '加序号并创建' : '保存并建档'}
          </button>
        </div>
      </form>
    </Modal>
  );
}
