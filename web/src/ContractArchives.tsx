import { useEffect, useRef, useState } from 'react';
import { api, Icon, Modal, msg, Notice, projectTitle, type ID } from './shared';
import TodoProjectPicker, { type TodoProject } from './TodoProjectPicker';

type ArchiveLink = Omit<TodoProject, 'kind'> & { date: string };

export default function ContractArchives({ id, token, subjects, revision, create }: {
  id: ID;
  token: string;
  subjects: string[];
  revision: number;
  create: () => void;
}) {
  const [archives, setArchives] = useState<ArchiveLink[] | null>(null);
  const [pick, setPick] = useState(false);
  const [selected, setSelected] = useState<TodoProject | null>(null);
  const [busy, setBusy] = useState(false);
  const [loadError, setLoadError] = useState('');
  const [actionError, setActionError] = useState('');
  const [sequence, setSequence] = useState(0);
  const locked = useRef(false);
  const endpoint = '/records/' + encodeURIComponent(id) + '/archives';

  useEffect(() => {
    const controller = new AbortController();
    setLoadError('');
    api<ArchiveLink[]>(endpoint, { signal: controller.signal })
      .then((result) => {
        if (!controller.signal.aborted) setArchives(result);
      })
      .catch((err) => {
        if (!controller.signal.aborted) setLoadError(msg(err));
      });
    return () => controller.abort();
  }, [endpoint, sequence, revision]);

  function startPicking() {
    setActionError('');
    setSelected(null);
    setPick(true);
  }

  async function changeLink(archiveId: number, linked: boolean) {
    if (locked.current) return;
    locked.current = true;
    setBusy(true);
    setActionError('');
    try {
      await api(endpoint + '/' + archiveId, { method: linked ? 'PUT' : 'DELETE', token });
      setSequence((value) => value + 1);
      if (linked) setPick(false);
    } catch (err) {
      setActionError(msg(err));
    } finally {
      locked.current = false;
      setBusy(false);
    }
  }

  const alreadyLinked = selected && archives?.some((archive) => archive.id === selected.id);
  return (
    <section className="project-panel project-archives" aria-labelledby="contract-archives-title">
      <div className="project-panel-heading">
        <h2 id="contract-archives-title">关联档案{archives && <small>{archives.length}</small>}</h2>
        <div className="project-archives-actions">
          <button type="button" className="btn small" disabled={busy} onClick={startPicking}>
            关联已有档案
          </button>
          <button type="button" className="btn primary small" disabled={busy} onClick={create}>
            <Icon name="plus" size={15} /> 新增档案
          </button>
        </div>
      </div>
      {loadError && <Notice>
        {loadError}{' '}
        <button type="button" className="text-btn" onClick={() => setSequence(value => value + 1)}>重新读取</button>
      </Notice>}
      {!pick && <Notice>{actionError}</Notice>}
      {archives?.length ? (
        <ul className="files">
          {archives.map((archive) => (
            <li key={archive.id}>
              <Icon name="archive" />
              <div>
                <a className="row-title" href={'#archive/' + archive.id}>{projectTitle(archive)}</a>
                <small>{[archive.subject, archive.company, archive.contract_number, archive.date].filter(Boolean).join(' · ')}</small>
              </div>
              <button type="button" className="text-btn archive-unlink" disabled={busy}
                aria-label={'解除关联 ' + projectTitle(archive)} onClick={() => void changeLink(archive.id, false)}>
                解除关联
              </button>
            </li>
          ))}
        </ul>
      ) : !loadError && <p className="hint">
        {archives ? '暂无关联档案。' : '正在读取关联档案…'}
      </p>}
      {pick && <Modal title="关联已有档案" locked={busy} onClose={() => setPick(false)}>
        <div className="modal-body">
          <TodoProjectPicker kind="archive" subjects={subjects} project={selected}
            onSelect={(archive) => { setSelected(archive); setActionError(''); }} />
          {alreadyLinked && <p className="hint">该档案已关联。</p>}
          <Notice>{actionError}</Notice>
        </div>
        <div className="modal-footer">
          <button type="button" className="btn" disabled={busy} onClick={() => setPick(false)}>取消</button>
          <button type="button" className="btn primary" disabled={!selected || busy || Boolean(alreadyLinked)}
            onClick={() => { if (selected) void changeLink(selected.id, true); }}>
            {busy ? '正在关联…' : '确认关联'}
          </button>
        </div>
      </Modal>}
    </section>
  );
}
