import { useState } from 'react';
import { api, chooseDir, Field, Icon, Modal, msg, Notice, type Settings } from './shared';

const tabNames = {
  workspace: '工作目录',
  subjects: '主体管理',
  backup: '备份与恢复',
} as const;
export type SettingsTab = keyof typeof tabNames;

export default function SettingsDialog({
  initial,
  updated,
  onClose,
  firstTab = 'workspace',
}: {
  initial: Settings;
  updated: (settings: Settings) => void;
  onClose: () => void;
  firstTab?: SettingsTab;
}) {
  const [tab, setTab] = useState<SettingsTab>(firstTab);
  const [current, setCurrent] = useState(initial);
  const [workspace, setWorkspace] = useState(initial.workspace ?? '');
  const [subjectName, setSubjectName] = useState('');
  const [backupDir, setBackupDir] = useState(initial.backup_dir ?? '');
  const [time, setTime] = useState(initial.backup_time);
  const [keep, setKeep] = useState(String(initial.backup_keep));
  const [archive, setArchive] = useState('');
  const [destination, setDestination] = useState('');
  const [success, setSuccess] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState('');
  const [restoring, setRestoring] = useState(false);
  async function reload() {
    const result = await api<Settings>('/settings');
    setCurrent(result);
    updated(result);
    return result;
  }
  async function action(label: string, fn: () => Promise<void>) {
    setBusy(label);
    setError('');
    setSuccess('');
    try {
      await fn();
    } catch (err) {
      setError(msg(err));
    } finally {
      setBusy('');
    }
  }
  function picker(
    text: string,
    value: string,
    change: (v: string) => void,
    placeholder = '输入本机绝对路径',
  ) {
    return (
      <div className="pick-field">
        <Field label={text}>
          <input
            value={value}
            required
            onChange={(e) => change(e.target.value)}
            placeholder={placeholder}
          />
        </Field>
        <button
          type="button"
          className="btn"
          disabled={!!busy}
          onClick={() =>
            action('选择目录', async () => {
              const path = await chooseDir(current.token);
              if (path) change(path);
            })
          }
        >
          <Icon name="folderOpen" size={16} />
          选择
        </button>
      </div>
    );
  }
  async function save() {
    await action('保存设置', async () => {
      const data =
        tab === 'workspace'
          ? { workspace: workspace.trim() }
          : { backup_dir: backupDir.trim(), backup_time: time, backup_keep: Number(keep) };
      await api('/settings', { method: 'PUT', data, token: current.token });
      const fresh = await reload();
      setWorkspace(fresh.workspace ?? '');
      setBackupDir(fresh.backup_dir ?? '');
      setTime(fresh.backup_time);
      setKeep(String(fresh.backup_keep));
      setSuccess('设置已保存。');
    });
  }
  async function addSubject() {
    const name = subjectName.trim();
    if (!name || busy) return;
    await action('正在新增主体', async () => {
      const fresh = await api<Settings>('/settings/subjects', {
        data: { name },
        token: current.token,
      });
      setCurrent(fresh);
      updated(fresh);
      setSubjectName('');
      setSuccess('主体已添加。');
    });
  }
  const backupDirty =
    backupDir.trim() !== (current.backup_dir ?? '') ||
    time !== current.backup_time ||
    Number(keep) !== current.backup_keep;
  return (
    <Modal title="工作台设置" onClose={onClose} locked={!!busy}>
      <div className="modal-body">
        <div className="segmented" aria-label="设置分类">
          {(Object.keys(tabNames) as SettingsTab[]).map((item) => (
            <button
              key={item}
              className={tab === item ? 'selected' : ''}
              aria-pressed={tab === item}
              disabled={!!busy}
              onClick={() => {
                setTab(item);
                setError('');
                setSuccess('');
              }}
            >
              {tabNames[item]}
            </button>
          ))}
        </div>
        {tab === 'subjects' ? (
          <section aria-label="已配置主体">
            <p className="hint">主体是经办该项目的公司，用于台账筛选和本机文件夹命名。</p>
            <form
              className="pick-field"
              onSubmit={(e) => {
                e.preventDefault();
                void addSubject();
              }}
            >
              <Field label="主体名称">
                <input
                  required
                  maxLength={80}
                  value={subjectName}
                  onChange={(e) => setSubjectName(e.target.value)}
                  placeholder="输入子公司名称"
                  disabled={!!busy}
                />
              </Field>
              <button className="btn primary" type="submit" disabled={!!busy || !subjectName.trim()}>
                <Icon name="plus" size={16} />
                新增主体
              </button>
            </form>
            {current.subjects?.length ? (
              <ul className="configured-subjects">
                {current.subjects.map((name) => <li key={name}>{name}</li>)}
              </ul>
            ) : <p className="hint">暂无主体。</p>}
          </section>
        ) : <form
          id="settings-form"
          onSubmit={(e) => {
            e.preventDefault();
            void save();
          }}
        >
          {tab === 'workspace' ? (
            <>
              {picker('本机工作目录', workspace, setWorkspace)}
              <p className="hint">工作台按合同审核、档案库、法务催款、诉讼仲裁分别存放原件。</p>
            </>
          ) : (
            <>
              {picker('备份保存目录', backupDir, setBackupDir)}
              <div className="field-grid top-gap">
                <Field label="每日备份时间">
                  <input type="time" required value={time} onChange={(e) => setTime(e.target.value)} />
                </Field>
                <Field label="保留备份数量">
                  <input
                    type="number"
                    min="1"
                    step="1"
                    required
                    value={keep}
                    onChange={(e) => setKeep(e.target.value)}
                  />
                </Field>
              </div>
            </>
          )}
        </form>}
        {tab === 'backup' && (
          <>
            <div className="backup-card">
              <div>
                <span className="section-label">
                  <Icon name="clock" size={16} />
                  最近成功备份
                </span>
                <p>{current.last_backup || '暂无成功备份'}</p>
              </div>
              <button
                className="btn small"
                disabled={!!busy || backupDirty}
                title={backupDirty ? '请先保存备份设置' : undefined}
                onClick={() =>
                  action('正在备份', async () => {
                    try {
                      const result = await api<{ archive: string }>('/backup', {
                        data: {},
                        token: current.token,
                      });
                      setArchive(result.archive);
                      setSuccess('备份已完成。备份包位置：' + result.archive);
                    } finally {
                      await reload();
                    }
                  })
                }
              >
                <Icon name="backup" size={15} />
                立即备份
              </button>
            </div>
            {backupDirty && <p className="hint">请先保存新的备份设置，再执行手动备份。</p>}
            {current.backup_error && <Notice>{'最近备份异常：' + current.backup_error}</Notice>}
            <div className="restore-block">
              <button
                className="restore-trigger"
                disabled={!!busy}
                onClick={() => setRestoring(!restoring)}
                aria-expanded={restoring}
              >
                <span>
                  <Icon name="archive" size={17} />
                  从备份恢复
                </span>
                <Icon name={restoring ? 'down' : 'chevron'} size={16} />
              </button>
              {restoring && (
                <form
                  className="restore-form"
                  onSubmit={(e) => {
                    e.preventDefault();
                    void action('正在恢复', async () => {
                      const result = await api<{
                        destination?: string;
                        path?: string;
                        state_dir?: string;
                        workspace_root?: string;
                        message?: string;
                      }>('/restore', {
                        data: { archive: archive.trim(), destination: destination.trim() },
                        token: current.token,
                      });
                      const dest = result.destination ?? result.path ?? destination.trim();
                      setSuccess(
                        '恢复完成。恢复位置：' +
                          dest +
                          '。' +
                          (result.state_dir
                            ? '关闭旧实例后，以 python start.py --state-dir 指定此目录启动：' +
                              result.state_dir
                            : '请按照启动说明打开恢复后的独立工作台。'),
                      );
                    });
                  }}
                >
                  <Field label="备份包的完整路径">
                    <input
                      required
                      value={archive}
                      onChange={(e) => setArchive(e.target.value)}
                      placeholder="输入本机备份包文件路径"
                    />
                  </Field>
                  {picker('恢复到空目录', destination, setDestination)}
                  <p className="hint">恢复后可从新位置独立启动，当前工作台继续使用原数据。</p>
                  <button className="btn" disabled={!!busy || !archive.trim() || !destination.trim()}>
                    恢复到此目录
                  </button>
                </form>
              )}
            </div>
          </>
        )}
        {busy && (
          <div className="hint" role="status">
            {busy}…
          </div>
        )}
        <Notice>{error}</Notice>
        <Notice positive>{success}</Notice>
      </div>
      <div className="modal-footer">
        <button className="btn" disabled={!!busy} onClick={onClose}>
          关闭
        </button>
        {tab !== 'subjects' && <button
          className="btn primary"
          type="submit"
          form="settings-form"
          disabled={!!busy || (tab === 'workspace' && !workspace.trim())}
        >
          <Icon name="check" size={16} />
          保存设置
        </button>}
      </div>
    </Modal>
  );
}
