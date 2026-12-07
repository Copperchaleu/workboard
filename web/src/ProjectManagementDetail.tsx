import { useRef, useState, type FormEvent } from 'react';
import { ManagedProjectEditor } from './ProjectManagementForms';
import TodoProjectPicker, { type TodoProject } from './TodoProjectPicker';
import { api, Field, Icon, ledgerKinds, Modal, msg, Notice, nouns, registrationDateLabel, type Kind } from './shared';
import {
  activityLabel, activityRecordHref, projectStatuses, type LegacyProjectPlan, type ProjectActivity, type ProjectDetail,
  type ProjectRecordTarget,
} from './managed-projects';

function AddMilestone({ project, subjects, token, close, linked, create }: {
  project: ProjectDetail;
  subjects: string[];
  token: string;
  close: () => void;
  linked: () => void;
  create: (target: ProjectRecordTarget) => void;
}) {
  const [kind, setKind] = useState<Kind>('contract');
  const [selected, setSelected] = useState<TodoProject | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const locked = useRef(false);
  const alreadyLinked = selected && project.timeline.some(item =>
    item.type === 'milestone' && item.record_id === selected.id);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!selected || alreadyLinked || locked.current) return;
    locked.current = true;
    setBusy(true);
    setError('');
    try {
      await api('/projects/' + project.id + '/records/' + selected.id, { method: 'PUT', token });
      linked();
    } catch (err) {
      setError(msg(err));
    } finally {
      locked.current = false;
      setBusy(false);
    }
  }

  return (
    <Modal title="添加里程碑" onClose={close} locked={busy}>
      <form onSubmit={submit}>
        <div className="modal-body">
          <fieldset className="entry-fields" disabled={busy}>
            <div className="managed-ledger-setup">
              <Field label="台账类型">
                <select value={kind} onChange={(e) => {
                  setKind(e.target.value as Kind);
                  setSelected(null);
                  setError('');
                }}>
                  {ledgerKinds.map(key => <option key={key} value={key}>{nouns[key].label}</option>)}
                </select>
              </Field>
              <button className="btn" type="button" onClick={() => create({ project, kind })}>
                <Icon name="plus" size={15} />{nouns[kind].create}
              </button>
            </div>
            <TodoProjectPicker key={kind} kind={kind} subjects={subjects} project={selected} collapseOnSelect
              itemName="台账" onSelect={(record) => { setSelected(record); setError(''); }} />
          </fieldset>
          {alreadyLinked && <p className="hint">这条台账已是本项目的里程碑。</p>}
          <Notice>{error}</Notice>
        </div>
        <div className="modal-footer">
          <button type="button" className="btn" onClick={close} disabled={busy}>取消</button>
          <button type="submit" className="btn primary" disabled={busy || !selected || Boolean(alreadyLinked)}>
            {busy ? '关联中…' : '关联已有台账'}
          </button>
        </div>
      </form>
    </Modal>
  );
}

function ProjectTimeline({ timeline, add, unlink, busy, error }: {
  timeline: ProjectActivity[];
  add: () => void;
  unlink: (recordId: number) => void;
  busy: boolean;
  error: string;
}) {
  return (
    <section className="project-panel" aria-labelledby="managed-timeline-title">
      <div className="project-panel-heading managed-panel-heading">
        <h2 id="managed-timeline-title">项目时间线</h2>
        <button type="button" className="btn primary small" disabled={busy} onClick={add}>
          <Icon name="plus" size={15} />添加里程碑
        </button>
      </div>
      <Notice>{error}</Notice>
      {timeline.length ? (
        <ol className="managed-timeline">
          {timeline.map(item => {
            const milestone = item.type === 'milestone';
            return (
              <li key={item.id} data-activity-type={item.type}>
                <time dateTime={item.date} title={milestone ? registrationDateLabel(item.record_kind) : undefined}>{item.date}</time>
                <div className="managed-timeline-entry">
                  <div className="managed-timeline-heading">
                    <span className="managed-tag" data-type={item.type}>{activityLabel(item)}</span>
                    <a className="row-title" href={activityRecordHref(item)}>{item.title}</a>
                  </div>
                  <div className="managed-timeline-meta">
                    <small>{[nouns[item.record_kind].label, item.record_number].filter(Boolean).join(' · ')}</small>
                    {milestone && (
                      <button type="button" className="text-btn managed-unlink" disabled={busy}
                        aria-label={'解除关联 ' + item.title} onClick={() => unlink(item.record_id)}>解除关联</button>
                    )}
                  </div>
                  {item.note && <p>{item.note}</p>}
                  {item.payment !== null && <p className="managed-payment">回款 {item.payment} 万元</p>}
                  {item.promise_date && <p>客户承诺日期 {item.promise_date}</p>}
                </div>
              </li>
            );
          })}
        </ol>
      ) : <p className="managed-panel-hint">添加一条台账作为项目的第一个里程碑。</p>}
    </section>
  );
}

function LegacyPlans({ plans }: { plans: LegacyProjectPlan[] }) {
  if (!plans.length) return null;
  return (
    <details className="project-panel managed-legacy-plans">
      <summary>历史计划</summary>
      <ul>
        {plans.map(plan => (
          <li key={plan.id}>
            <strong>{plan.title}</strong>
            <span>{projectStatuses[plan.status]}</span>
            {plan.planned_date && <span>计划日期 {plan.planned_date}</span>}
            {plan.completed_date && <span>完成日期 {plan.completed_date}</span>}
          </li>
        ))}
      </ul>
    </details>
  );
}

export default function ProjectManagementDetail({ project, token, subjects, manageSubjects, changed, createRecord }: {
  project: ProjectDetail;
  token: string;
  subjects: string[];
  manageSubjects: () => void;
  changed: () => void;
  createRecord: (target: ProjectRecordTarget) => void;
}) {
  const [editor, setEditor] = useState<'project' | 'milestone' | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const locked = useRef(false);
  const close = () => setEditor(null);

  function editorSaved() {
    close();
    changed();
  }

  async function unlink(recordId: number) {
    if (locked.current) return;
    locked.current = true;
    setBusy(true);
    setError('');
    try {
      await api('/projects/' + project.id + '/records/' + recordId, { token, method: 'DELETE' });
      changed();
    } catch (err) {
      setError(msg(err));
    } finally {
      locked.current = false;
      setBusy(false);
    }
  }

  return (
    <article className="project-page managed-project-detail">
      <a className="project-return" href="#projects"><Icon name="arrow" size={15} />返回项目列表</a>
      <header className="project-header">
        <h1>{project.title}</h1>
        <button type="button" className="btn" onClick={() => setEditor('project')}>
          <Icon name="edit" size={15} />编辑项目
        </button>
      </header>
      <div className="project-sections">
        <section className="project-registration" aria-labelledby="managed-project-info">
          <h2 id="managed-project-info">项目信息</h2>
          <dl className="project-info-fields">
            <div><dt>主体</dt><dd>{project.subject}</dd></div>
            <div><dt>对方单位名称</dt><dd>{project.company || '—'}</dd></div>
            <div><dt>项目编号</dt><dd>{project.project_number || '—'}</dd></div>
            <div><dt>项目状态</dt><dd><span className="managed-status" data-status={project.status}>
              {projectStatuses[project.status]}
            </span></dd></div>
          </dl>
          {project.note && <p className="managed-project-note">{project.note}</p>}
        </section>

        <ProjectTimeline timeline={project.timeline} add={() => setEditor('milestone')}
          unlink={(id) => void unlink(id)} busy={busy} error={error} />
        <LegacyPlans plans={project.legacy_plans} />
      </div>
      {editor === 'project' && <ManagedProjectEditor project={project} token={token} subjects={subjects}
        manageSubjects={manageSubjects} close={close} saved={editorSaved} />}
      {editor === 'milestone' && <AddMilestone project={project} subjects={subjects} token={token} close={close}
        linked={editorSaved} create={(target) => { close(); createRecord(target); }} />}
    </article>
  );
}
