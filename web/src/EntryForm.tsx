import { lazy, Suspense, useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react';
import type { ProjectRecordTarget } from './managed-projects';
import './entry-form.css';
import {
  api,
  ApiError,
  DateInput,
  Field,
  Icon,
  localDate,
  Modal,
  msg,
  nouns,
  registrationDateLabel,
  types,
  type Entry,
  type EntryData,
  type Kind,
} from './shared';

const ContractTypeAutocomplete = lazy(() => import('./ContractTypeAutocomplete'));

interface Props {
  kind: Kind;
  entry?: Entry;
  archiveFrom?: Entry;
  managedRecord?: ProjectRecordTarget;
  contractTypes?: string[];
  token: string;
  subjects: string[];
  manageSubjects: () => void;
  attachments?: ReactNode;
  readingAttachments?: boolean;
  onSaving?: (saving: boolean) => void;
  onClose: () => void;
  onSave: (entry: Entry) => void;
}
interface PreviewRequest {
  input: EntryData;
  suffix: boolean;
}
interface Preview extends PreviewRequest {
  folder_name: string;
  path: string;
}
export function SubjectField({
  subjects,
  value,
  legacy,
  onChange,
  manageSubjects,
}: {
  subjects: string[];
  value: string;
  legacy: boolean;
  onChange: (value: string) => void;
  manageSubjects: () => void;
}) {
  return (
    <div className="entry-subject-field">
      <Field label="主体">
        <select
          aria-label="主体"
          required={!legacy}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          disabled={!subjects.length}
        >
          <option value="" disabled={!legacy}>
            {legacy ? '待补录' : subjects.length ? '请选择主体' : '暂无已配置主体'}
          </option>
          {value && !subjects.includes(value) && (
            <option value={value} disabled>
              {value}（不可用）
            </option>
          )}
          {subjects.map((subject) => (
            <option key={subject} value={subject}>
              {subject}
            </option>
          ))}
        </select>
      </Field>
      {!subjects.length && (
        <button type="button" className="btn" onClick={manageSubjects}>
          <Icon name="plus" size={15} />
          新增主体
        </button>
      )}
    </div>
  );
}
export default function EntryForm({
  kind,
  entry,
  archiveFrom,
  managedRecord,
  contractTypes = types,
  token,
  subjects,
  manageSubjects,
  attachments,
  readingAttachments,
  onSaving,
  onClose,
  onSave,
}: Props) {
  const contract = kind === 'contract';
  const source = entry ?? archiveFrom;
  const initial = source ?? managedRecord?.project;
  const legacySubject = Boolean(entry && !entry.subject?.trim());
  const legacyNumber = Boolean(entry && !entry.contract_number?.trim());
  const [data, setData] = useState<EntryData>(() => ({
    kind,
    subject: initial?.subject ?? '',
    date: entry?.date ?? localDate(),
    company: initial?.company ?? '',
    title: initial?.title ?? '',
    contract_type: entry?.contract_type ?? (contract ? '' : null),
    contract_number: source?.contract_number ?? '',
    sales: entry?.sales ?? '',
    amount: source?.amount ?? null,
  }));
  const [preview, setPreview] = useState<Preview | null>(null);
  const [failure, setFailure] = useState<(PreviewRequest & { message: string }) | null>(null);
  const [error, setError] = useState('');
  const [collision, setCollision] = useState(false);
  const [busy, setBusy] = useState(false);
  const lock = useRef(false);
  const requestId = useRef(crypto.randomUUID());
  const ready = !!(
    (data.subject ? subjects.includes(data.subject) : legacySubject) &&
    data.date &&
    (contract
      ? data.contract_type?.trim()
      : (legacyNumber || data.contract_number.trim()) && data.company.trim() && data.title.trim())
  );
  const current = (request: PreviewRequest | null) =>
    request?.input === data && request.suffix === collision;
  const previewError = current(failure) ? failure?.message : '';
  const canSave = ready && current(preview) && !previewError;
  const recordId = entry?.id;
  useEffect(() => {
    if (!ready) return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      api<{ folder_name: string; path: string }>('/preview', {
        data: {
          ...data,
          ...(recordId !== undefined ? { record_id: recordId } : {}),
          ...(collision ? { allow_suffix: true } : {}),
        },
        token,
        signal: controller.signal,
      })
        .then((value) => {
          if (!controller.signal.aborted) setPreview({ ...value, input: data, suffix: collision });
        })
        .catch((err) => {
          if (!controller.signal.aborted)
            setFailure({ input: data, suffix: collision, message: msg(err) });
        });
    }, 180);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [data, ready, token, recordId, collision]);
  const set = (key: keyof EntryData, value: string | null) => {
    setData((prev) => ({ ...prev, [key]: value }));
    setCollision(false);
    setError('');
    requestId.current = crypto.randomUUID();
  };
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (lock.current || readingAttachments || !canSave) return;
    lock.current = true;
    onSaving?.(true);
    setBusy(true);
    setError('');
    try {
      const result = await api<Entry>(entry ? '/records/' + entry.id : '/records', {
        method: entry ? 'PUT' : 'POST',
        data: entry ? data : {
          ...data,
          request_id: requestId.current,
          allow_suffix: collision,
          ...(archiveFrom ? { source_contract_id: Number(archiveFrom.id) } : {}),
          ...(managedRecord ? { project_id: managedRecord.project.id } : {}),
        },
        token,
      });
      onSave(result);
    } catch (err) {
      if (
        !entry &&
        err instanceof ApiError &&
        err.status === 409 &&
        /目录名称已存在，可选择添加序号/.test(err.message)
      ) {
        setCollision(true);
        setError(err.message);
      } else {
        setError(msg(err));
      }
    } finally {
      lock.current = false;
      onSaving?.(false);
      setBusy(false);
    }
  }
  const waiting = ready && !canSave && !previewError;
  const feedback = collision && error ? error + ' 请核对带序号的目录预览后确认创建。' : error;
  return (
    <Modal
      className="entry-dialog"
      title={entry ? '编辑登记信息' : nouns[kind].create}
      onClose={onClose}
      locked={busy}
    >
      <form className="entry-form" onSubmit={save}>
        <div className="modal-body">
          <fieldset className="field-grid entry-fields" disabled={busy}>
            <SubjectField
              subjects={subjects}
              value={data.subject ?? ''}
              legacy={legacySubject}
              onChange={(subject) => set('subject', subject)}
              manageSubjects={manageSubjects}
            />
            <Field label={registrationDateLabel(kind)}>
              <DateInput
                required
                value={data.date}
                onChange={(e) => set('date', e.target.value)}
              />
            </Field>
            {contract && (
              <Field label="合同类型">
                <Suspense fallback={
                  <input required maxLength={80} value={data.contract_type ?? ''}
                    placeholder="选择或输入合同类型" onChange={(event) => set('contract_type', event.target.value)} />
                }>
                  <ContractTypeAutocomplete value={data.contract_type ?? ''} choices={contractTypes}
                    disabled={busy} onChange={(value) => set('contract_type', value)} />
                </Suspense>
              </Field>
            )}
            <Field full={contract} label="合同编号" optional={contract}>
              <input
                required={!contract && !legacyNumber}
                value={data.contract_number}
                onChange={(e) => set('contract_number', e.target.value)}
                placeholder={!contract && legacyNumber ? '历史记录，可补录合同编号' : '填写合同编号'}
              />
            </Field>
            <Field full label={contract ? '客户／对方客户名称' : '客户名称'} optional={contract}>
              <input
                required={!contract}
                value={data.company}
                onChange={(e) => set('company', e.target.value)}
                placeholder="填写单位全称"
              />
            </Field>
            <Field full label="项目名称" optional={contract}>
              <input
                required={!contract}
                value={data.title}
                onChange={(e) => set('title', e.target.value)}
                placeholder="填写用于登记的项目名称"
              />
            </Field>
            <Field label="合同金额（万元）" optional>
              <input
                inputMode="decimal"
                value={data.amount ?? ''}
                onChange={(e) => set('amount', e.target.value || null)}
                placeholder="如 12.8"
              />
            </Field>
            <Field label={contract ? '对接人' : '销售人员姓名'} optional>
              <input
                value={data.sales}
                onChange={(e) => set('sales', e.target.value)}
                placeholder="填写姓名"
              />
            </Field>
          </fieldset>
          {attachments}
          <div className="path-preview entry-preview">
            <div className="section-label">
              <Icon name="folder" size={16} />
              {entry ? '目录更名预览' : '文件夹命名预览'}
              {waiting && <span className="preview-status">更新中…</span>}
            </div>
            <div className="entry-preview-content" tabIndex={0} aria-label="文件夹预览内容">
              {entry && <div className="original-path">当前名称　{entry.folder_name}</div>}
              {previewError && (
                <div className="preview-error" role="alert">
                  {previewError}
                </div>
              )}
              {ready && preview && !previewError ? (
                <>
                  <div className="preview-name">{preview.folder_name}</div>
                  <div className="path">{preview.path}</div>
                </>
              ) : (
                !previewError && (
                  <div className="preview-hint">
                    {ready ? '正在获取目录预览…' : '填写必填信息后显示文件夹名称。'}
                  </div>
                )
              )}
            </div>
          </div>
        </div>
        <div className="modal-footer entry-footer">
          {feedback && (
            <div className="entry-feedback" role="alert" tabIndex={0}>
              {feedback}
            </div>
          )}
          <button className="btn" type="button" onClick={onClose} disabled={busy}>
            取消
          </button>
          <button className="btn primary" disabled={busy || readingAttachments || !canSave} type="submit">
            <Icon name="check" size={16} />
            {busy ? '保存中…' : collision ? '加序号并创建' : entry ? '保存修改' : '保存并建档'}
          </button>
        </div>
      </form>
    </Modal>
  );
}
