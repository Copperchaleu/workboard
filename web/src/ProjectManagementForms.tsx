import { useRef, useState, type FormEvent } from 'react';
import { SubjectField } from './EntryForm';
import {
  projectStatuses, type ManagedProject, type ProjectStatus,
} from './managed-projects';
import { api, Field, Icon, Modal, msg, Notice } from './shared';

export function ManagedProjectEditor({ project, token, subjects, manageSubjects, close, saved }: {
  project?: ManagedProject;
  token: string;
  subjects: string[];
  manageSubjects: () => void;
  close: () => void;
  saved: (project: ManagedProject) => void;
}) {
  const [data, setData] = useState(() => ({
    subject: project?.subject ?? '',
    company: project?.company ?? '',
    title: project?.title ?? '',
    project_number: project?.project_number ?? '',
    status: project?.status ?? 'pending' as ProjectStatus,
    note: project?.note ?? '',
  }));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const request = useRef(crypto.randomUUID());
  const locked = useRef(false);
  const ready = subjects.includes(data.subject) && Boolean(data.title.trim());

  function update<Key extends keyof typeof data>(key: Key, value: (typeof data)[Key]) {
    request.current = crypto.randomUUID();
    setData((previous) => ({ ...previous, [key]: value }));
    setError('');
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (locked.current || !ready) return;
    locked.current = true;
    setBusy(true);
    setError('');
    try {
      const result = await api<ManagedProject>(project ? '/projects/' + project.id : '/projects', {
        token, method: project ? 'PUT' : 'POST',
        data: project ? data : { ...data, request_id: request.current },
      });
      saved(result);
    } catch (err) {
      setError(msg(err));
    } finally {
      locked.current = false;
      setBusy(false);
    }
  }

  return (
    <Modal title={project ? '编辑项目' : '新建项目'} onClose={close} locked={busy}>
      <form onSubmit={submit}>
        <div className="modal-body">
          <fieldset className="field-grid entry-fields" disabled={busy}>
            <SubjectField subjects={subjects} value={data.subject} legacy={false}
              onChange={(value) => update('subject', value)} manageSubjects={manageSubjects} />
            <Field full label="对方单位名称" optional>
              <input value={data.company} maxLength={200} onChange={(e) => update('company', e.target.value)} />
            </Field>
            <Field full label="项目名称">
              <input value={data.title} required maxLength={200} onChange={(e) => update('title', e.target.value)} />
            </Field>
            <Field label="项目编号" optional>
              <input value={data.project_number} maxLength={100} onChange={(e) => update('project_number', e.target.value)} />
            </Field>
            <Field label="项目状态">
              <select value={data.status} onChange={(e) => update('status', e.target.value as ProjectStatus)}>
                {Object.entries(projectStatuses).map(([value, name]) => <option key={value} value={value}>{name}</option>)}
              </select>
            </Field>
            <Field full label="项目备注" optional>
              <textarea className="managed-project-note-input" rows={3} maxLength={10000} value={data.note}
                onChange={(e) => update('note', e.target.value)} />
            </Field>
          </fieldset>
          <Notice>{error}</Notice>
        </div>
        <div className="modal-footer">
          <button type="button" className="btn" onClick={close} disabled={busy}>取消</button>
          <button type="submit" className="btn primary" disabled={busy || !ready}>
            <Icon name="check" size={15} />{busy ? '保存中…' : '保存项目'}
          </button>
        </div>
      </form>
    </Modal>
  );
}
