import { useEffect, useRef, useState } from 'react';
import ContactDial from './ContactDial';
import { isPhoneContactField } from './contact-phone';
import ContractArchives from './ContractArchives';
import { managedProjectHref } from './managed-projects';
import MatterTimeline from './MatterTimeline';
import { matterRegistrationGroups } from './MatterForm';
import ProjectQuickNotes from './ProjectQuickNotes';
import ProjectTodos from './ProjectTodos';
import {
  api,
  bytes,
  chooseDir,
  Field,
  Icon,
  isMatter,
  msg,
  Notice,
  projectTitle,
  registrationDateLabel,
  Status,
  type Entry,
  type ID,
  type Kind,
} from './shared';
import './detail-page.css';

interface DetailProps {
  id: ID;
  kind: Kind;
  fileRevision: number;
  token: string;
  subjects: string[];
  onClose: () => void;
  showTodos: (id: ID) => void;
  edit: (row: Entry) => void;
  createArchive: (row: Entry) => void;
  changed: () => void;
  readingAttachments: boolean;
  addFiles: (files: File[]) => void;
}

function Registration({ row }: { row: Entry }) {
  const fields = isMatter(row.kind)
    ? [
        ['项目编号', row.contract_number],
        ['客户名称', row.company],
        ['立项日期', row.date],
        ['合同金额（万元）', row.amount],
        ['紧急程度', row.priority],
        ['完成进度', (row.progress || '0') + '%'],
        ...(row.kind === 'litigation' ? [['开庭或仲裁日期', row.hearing_date]] : []),
      ]
    : [
        ['合同编号', row.contract_number || (row.kind === 'archive' ? '待补录' : '')],
        [registrationDateLabel(row.kind), row.date],
        ...(row.kind === 'contract' ? [['合同类型', row.contract_type]] : []),
        [row.kind === 'contract' ? '客户／对方客户名称' : '客户名称', row.company],
        ['合同金额（万元）', row.amount],
        [row.kind === 'contract' ? '对接人' : '销售人员', row.sales],
      ];
  return (
    <dl className="project-info-fields">
      <div>
        <dt>主体</dt>
        <dd>{row.subject || '待补录'}</dd>
      </div>
      {fields.map(([label, value]) => (
        <div key={label}>
          <dt>{label}</dt>
          <dd>
            {value || '—'}
            {label === '完成进度' && (
              <progress aria-label="项目完成进度" value={Number(row.progress) || 0} max={100} />
            )}
          </dd>
        </div>
      ))}
      {row.managed_project && (
        <div>
          <dt>所属项目</dt>
          <dd>
            <a className="row-title" href={managedProjectHref(row.managed_project.id)}>{row.managed_project.title}</a>
          </dd>
        </div>
      )}
    </dl>
  );
}

interface FileProps {
  row: Entry;
  token: string;
  reading: boolean;
  busy: boolean;
  readingAttachments: boolean;
  refresh: () => void;
  addFiles: DetailProps['addFiles'];
  lock: (busy: boolean) => void;
}
function RecordFiles({ row, token, reading, busy, readingAttachments, refresh, addFiles, lock }: FileProps) {
  const [movePath, setMovePath] = useState<string | null>(null);
  const [error, setError] = useState('');
  const locked = useRef(false);
  async function action(operation: () => Promise<void>) {
    if (locked.current) return;
    locked.current = true;
    lock(true);
    setError('');
    try {
      await operation();
    } catch (err) {
      setError(msg(err));
    } finally {
      locked.current = false;
      lock(false);
    }
  }
  function open(fileId?: ID) {
    return action(async () => {
      await api('/records/' + row.id + '/open', {
        data: fileId === undefined ? {} : { file_id: fileId },
        token,
      });
    });
  }
  return (
    <>
      <div className="project-panel-heading">
        <h2>
          项目文件 <small>{row.files?.length ?? row.file_count}</small>
        </h2>
        <button
          type="button"
          className="text-btn"
          disabled={busy || reading}
          onClick={() => {
            setError('');
            refresh();
          }}
        >
          <Icon name="refresh" size={15} />
          {reading ? '刷新中…' : '刷新文件'}
        </button>
      </div>
      <Notice>{error}</Notice>
      <div className="path-preview">
        <div className="project-folder-heading">
          <div className="section-label">
            <Icon name="folder" size={16} />
            本机文件夹
          </div>
          <Status available={row.available} />
        </div>
        <div className="preview-name">{row.folder_name}</div>
        <div className="path">{row.path}</div>
        {!row.available && (
          <Notice>{row.issue || '无法读取此文件夹。请检查磁盘连接，或重新定位到移动后的目录。'}</Notice>
        )}
        <div className="button-group">
          <button
            type="button"
            className="btn small"
            disabled={busy || !row.available}
            onClick={() => open()}
          >
            <Icon name="folderOpen" size={15} />
            打开文件夹
          </button>
          <button
            type="button"
            className="text-btn"
            disabled={busy}
            onClick={() => setMovePath(movePath === null ? row.path : null)}
          >
            {movePath === null ? '重新定位' : '取消定位'}
          </button>
        </div>
      </div>
      {movePath !== null && (
        <form
          className="relocate"
          onSubmit={(e) => {
            e.preventDefault();
            void action(async () => {
              await api('/records/' + row.id + '/relocate', { data: { path: movePath.trim() }, token });
              setMovePath(null);
              refresh();
            });
          }}
        >
          <Field label="已移动文件夹的完整路径">
            <input required value={movePath} onChange={(e) => setMovePath(e.target.value)} />
          </Field>
          <div className="button-group">
            <button
              type="button"
              className="btn small"
              disabled={busy}
              onClick={() =>
                action(async () => {
                  const path = await chooseDir(token);
                  if (path) setMovePath(path);
                })
              }
            >
              选择文件夹
            </button>
            <button className="btn primary small" disabled={busy || !movePath.trim()}>
              确认定位
            </button>
          </div>
        </form>
      )}
      {row.available && (
        <div className="draft-drop detail-drop">
          <label>
            将文件或文件夹拖到此项目，或
            <span>选择文件</span>
            <input
              type="file"
              multiple
              disabled={busy || readingAttachments}
              aria-label="选择文件"
              onChange={(e) => {
                const selected = Array.from(e.currentTarget.files ?? []);
                e.currentTarget.value = '';
                if (selected.length) addFiles(selected);
              }}
            />
          </label>
        </div>
      )}
      {row.files?.length ? (
        <ul className="files">
          {row.files.map((file) => (
            <li key={file.id}>
              <Icon name="docs" />
              <div>
                <strong>{file.name}</strong>
                <small>
                  {file.relative_path} · {bytes(file.size)}
                  {!file.available ? ' · 文件缺失' : ''}
                </small>
              </div>
              <button
                type="button"
                className="icon-btn"
                title={'打开 ' + file.name}
                aria-label={'打开 ' + file.relative_path}
                disabled={busy || !row.available || !file.available}
                onClick={() => open(file.id)}
              >
                <Icon name="open" size={16} />
              </button>
            </li>
          ))}
        </ul>
      ) : (
        <div className="empty-files">
          <Icon name="files" size={24} />
          <span>
            {row.available ? '文件夹内暂无文件。' : '文件夹暂不可访问，请检查磁盘连接或重新定位。'}
          </span>
        </div>
      )}
    </>
  );
}

export default function Details({
  id,
  kind,
  fileRevision,
  token,
  subjects,
  onClose,
  showTodos,
  edit,
  createArchive,
  changed,
  readingAttachments,
  addFiles,
}: DetailProps) {
  const [loaded, setRow] = useState<Entry | null>(null);
  const row = loaded?.kind === kind && String(loaded.id) === String(id) ? loaded : null;
  const [revision, setRevision] = useState(0);
  const [todoRevision, setTodoRevision] = useState(0);
  const [reading, setReading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const timelineRevision = useRef(0);
  const changedRef = useRef(changed);
  changedRef.current = changed;
  useEffect(() => {
    const controller = new AbortController();
    const timelineAtRead = timelineRevision.current;
    setReading(true);
    setError('');
    api<Entry>('/records/' + encodeURIComponent(id), { signal: controller.signal })
      .then((data) => {
        if (controller.signal.aborted) return;
        if (String(data.id) !== String(id) || data.kind !== kind) {
          setRow(null);
          setError('此项目不在当前台账中。');
          return;
        }
        setRow((current) =>
          current && current.id === data.id && timelineAtRead !== timelineRevision.current
            ? { ...data, timeline: current.timeline, recovered_amount: current.recovered_amount }
            : data,
        );
        changedRef.current();
      })
      .catch((err) => {
        if (!controller.signal.aborted) {
          setRow(null);
          setError(msg(err));
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setReading(false);
      });
    return () => controller.abort();
  }, [id, kind, revision, fileRevision]);
  const refresh = () => setRevision((v) => v + 1);
  const editButton = row && (
    <button type="button" className="btn primary" disabled={busy} onClick={() => edit(row)}>
      <Icon name="edit" size={15} />
      编辑登记信息
    </button>
  );
  const todosButton = row && (
    <button type="button" className="btn small" disabled={busy} onClick={() => showTodos(row.id)}>
      <Icon name="checkRing" size={15} />
      项目待办
    </button>
  );
  const files = row && (
    <RecordFiles
      row={row}
      token={token}
      reading={reading}
      busy={busy}
      readingAttachments={readingAttachments}
      lock={setBusy}
      refresh={refresh}
      addFiles={addFiles}
    />
  );
  const loading = (
    <div className="detail-loading">
      <Notice>{error}</Notice>
      {reading ? (
        <span role="status">正在读取记录…</span>
      ) : (
        <button type="button" className="btn" onClick={refresh}>
          重新读取
        </button>
      )}
    </div>
  );
  const matter = isMatter(kind);
  return (
    <article className="project-page" data-project-drop={row?.available ? kind : undefined}>
      <button type="button" className="project-return" onClick={onClose}>
        <Icon name="arrow" size={15} />
        返回列表
      </button>
      {row ? (
        <>
          <header className="project-header">
            <h1>{projectTitle(row)}</h1>
            {editButton}
          </header>
          <div className="project-sections">
            <section className="project-registration" aria-labelledby="project-information-title">
              <h2 id="project-information-title">项目信息</h2>
              <Registration row={row} />
              {matter && (
                <div
                  className={
                    'project-contact-groups' + (row.kind === 'litigation' ? ' litigation-contacts' : '')
                  }
                >
                  {matterRegistrationGroups(row.kind, 'detail').map((group) => (
                    <section key={group.title} aria-label={group.title}>
                      <h3>{group.title}</h3>
                      <dl className="project-info-fields">
                        {group.fields.map(([field, label]) => (
                          <div key={field}>
                            <dt>{label}</dt>
                            <dd>
                              {isPhoneContactField(field) ? (
                                <div className="contact-dial-value">
                                  <span>{row[field] || '—'}</span>
                                  <ContactDial label={label} value={row[field] ?? ''} />
                                </div>
                              ) : (row[field] || '—')}
                            </dd>
                          </div>
                        ))}
                      </dl>
                    </section>
                  ))}
                </div>
              )}
            </section>
            {row.kind === 'contract' && <ContractArchives id={row.id} token={token} subjects={subjects}
              revision={fileRevision} create={() => createArchive(row)} />}
            <div className="project-activity">
              <ProjectTodos key={row.id} id={row.id} kind={row.kind} revision={todoRevision}>
                {todosButton}
              </ProjectTodos>
              {matter ? (
                <section className="project-panel project-timeline-panel" aria-label="项目时间线">
                  <MatterTimeline
                    entry={row}
                    token={token}
                    onUpdate={(updated) => {
                      timelineRevision.current += 1;
                      setTodoRevision((value) => value + 1);
                      setRow(
                        (current) =>
                          current && {
                            ...current,
                            timeline: updated.timeline,
                            recovered_amount: updated.recovered_amount,
                          },
                      );
                      changedRef.current();
                    }}
                  />
                </section>
              ) : <ProjectQuickNotes key={'notes-' + row.id} id={row.id} />}
            </div>
            <section className="project-panel project-files-panel" aria-label="项目文件">
              {files}
            </section>
          </div>
        </>
      ) : (
        <>
          <header className="project-header">
            <h1>项目详情</h1>
          </header>
          {loading}
        </>
      )}
    </article>
  );
}
