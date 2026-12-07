import { useEffect, useState } from 'react';
import ProjectManagementDetail from './ProjectManagementDetail';
import { ManagedProjectEditor } from './ProjectManagementForms';
import { activityLabel, activityRecordHref, managedProjectHref, projectStatuses, type ProjectActivity, type ProjectDetail,
  type ProjectRecordTarget, type ProjectSummary } from './managed-projects';
import { api, Icon, msg, Notice } from './shared';
import './managed-projects.css';

interface Settings {
  token: string;
  subjects: string[];
  revision: number;
  manageSubjects: () => void;
}

function useProjectData<Result>(path: string, revision: number) {
  const [data, setData] = useState<Result | null>(null);
  const [error, setError] = useState('');
  const [reload, setReload] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    setError('');
    api<Result>(path, { signal: controller.signal }).then((result) => {
      if (!controller.signal.aborted) setData(result);
    }).catch((err) => {
      if (!controller.signal.aborted) setError(msg(err));
    });
    return () => controller.abort();
  }, [path, reload, revision]);

  return { data, error, refresh: () => setReload(count => count + 1) };
}

function LoadError({ error, refresh }: { error: string; refresh: () => void }) {
  return <Notice>{error} <button type="button" className="text-btn" onClick={refresh}>重试</button></Notice>;
}

function LatestActivity({ activity }: { activity: ProjectActivity }) {
  const payment = activity.payment !== null ? '回款 ' + activity.payment + ' 万元' : '';
  return (
    <div className="managed-latest">
      <time dateTime={activity.date}>{activity.date}</time>
      <span>{[activity.note || (payment ? '' : activityLabel(activity) + ' · ' + activity.title), payment]
        .filter(Boolean).join(' · ')}</span>
    </div>
  );
}

function ProjectList({ revision, token, subjects, manageSubjects }: Settings) {
  const { data, error, refresh } = useProjectData<ProjectSummary[]>('/projects', revision);
  const [editing, setEditing] = useState(false);
  const [query, setQuery] = useState('');
  const [subject, setSubject] = useState('');
  const [status, setStatus] = useState('');
  const search = query.trim().toLocaleLowerCase();
  const visible = (data ?? []).filter(project => (!subject || project.subject === subject) &&
    (!status || project.status === status) && (!search ||
      [project.subject, project.company, project.title, project.project_number]
        .some(value => value.toLocaleLowerCase().includes(search))));

  return (
    <>
      <div className="page-heading">
        <h1>项目管理</h1>
        <button className="btn primary main-create" type="button" onClick={() => setEditing(true)}>
          <Icon name="plus" size={18} />新建项目
        </button>
      </div>
      <section className="ledger managed-project-list" aria-label="项目列表">
        <div className="toolbar managed-project-filters">
          <div className="searchbox">
            <Icon name="search" size={17} />
            <input aria-label="搜索项目" placeholder="搜索主体、对方单位、项目名称或编号" type="search"
              value={query} onChange={(e) => setQuery(e.target.value)} />
          </div>
          <select className="matter-sort" aria-label="按主体筛选" value={subject} onChange={(e) => setSubject(e.target.value)}>
            <option value="">全部主体</option>
            {[...new Set([...subjects, ...(data ?? []).map(project => project.subject)])]
              .map(name => <option key={name}>{name}</option>)}
          </select>
          <select className="matter-sort" aria-label="按项目状态筛选" value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="">全部状态</option>
            {Object.entries(projectStatuses).map(([value, name]) => <option value={value} key={value}>{name}</option>)}
          </select>
        </div>
        {error && <LoadError error={error} refresh={refresh} />}
        {visible.length ? (
          <div className="table-scroll">
            <table className="managed-project-table">
              <thead><tr>
                {['主体', '对方单位名称', '项目名称', '项目编号', '项目状态', '最近里程碑', '最近进展']
                  .map(label => <th key={label} scope="col">{label}</th>)}
              </tr></thead>
              <tbody>
                {visible.map(project => (
                  <tr key={project.id}>
                    <td>{project.subject}</td>
                    <td>{project.company || '—'}</td>
                    <td className="project-cell"><a className="row-title" href={managedProjectHref(project.id)}>{project.title}</a></td>
                    <td>{project.project_number || '—'}</td>
                    <td><span className="managed-status" data-status={project.status}>{projectStatuses[project.status]}</span></td>
                    <td>{project.latest_milestone ? (
                      <div className="managed-latest">
                        <time dateTime={project.latest_milestone.date}>{project.latest_milestone.date}</time>
                        <a className="row-title" href={activityRecordHref(project.latest_milestone)}>{project.latest_milestone.title}</a>
                      </div>
                    ) : '—'}</td>
                    <td>{project.latest_activity ? <LatestActivity activity={project.latest_activity} /> : '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : !error && <p className="managed-list-message">{data
          ? data.length ? '没有匹配的项目。' : '暂无项目。' : '正在读取项目…'}</p>}
      </section>
      {editing && <ManagedProjectEditor token={token} subjects={subjects} manageSubjects={manageSubjects}
        close={() => setEditing(false)} saved={(project) => { window.location.hash = managedProjectHref(project.id); }} />}
    </>
  );
}

function ProjectDetailsRoute({ id, revision, createRecord, ...settings }: Settings & {
  id: number;
  createRecord: (target: ProjectRecordTarget) => void;
}) {
  const { data, error, refresh } = useProjectData<ProjectDetail>('/projects/' + id, revision);
  return (
    <>
      {error && <LoadError error={error} refresh={refresh} />}
      {data ? <ProjectManagementDetail project={data} {...settings} changed={refresh} createRecord={createRecord} />
        : error ? <a className="project-return" href="#projects"><Icon name="arrow" size={15} />返回项目列表</a>
          : <p role="status">正在读取项目…</p>}
    </>
  );
}

export default function ProjectManagement({ id, createRecord, ...settings }: Settings & {
  id: number | null;
  createRecord: (target: ProjectRecordTarget) => void;
}) {
  return id === null ? <ProjectList {...settings} />
    : <ProjectDetailsRoute key={id} id={id} createRecord={createRecord} {...settings} />;
}
