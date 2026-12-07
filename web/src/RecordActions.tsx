import { useState } from 'react';
import { attachmentCount, folderPayload, type Attachment } from './attachments';
import { api, Modal, msg, Notice, projectTitle, type Entry, type ID } from './shared';

export function DeleteRecord({ row, token, cancel, done }: {
  row: Entry; token: string; cancel: () => void; done: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function remove() {
    setBusy(true);
    try {
      await api('/records/' + row.id, { method: 'DELETE', token });
      done();
    } catch (err) {
      setError(msg(err));
      setBusy(false);
    }
  }
  return <Modal title="删除台账记录" onClose={cancel} locked={busy}>
    <div className="modal-body"><p>从台账中删除“{projectTitle(row)}”？本地文件夹和原件将保留。</p>
      <p className="hint">主体　{row.subject || '待补录'}</p>
      <div className="path">{row.path}</div><Notice>{error}</Notice></div>
    <div className="modal-footer"><button className="btn" onClick={cancel} disabled={busy}>取消</button>
      <button className="btn delete-confirm" onClick={remove} disabled={busy}>{busy ? '正在删除…' : '确认删除记录'}</button></div>
  </Modal>;
}

export function ChooseDestination({ attachments, rows, reading, error, cancel, select }: {
  attachments: Attachment[]; rows: Entry[]; reading: boolean; error: string; cancel: () => void; select: (row: Entry) => void;
}) {
  const [query, setQuery] = useState('');
  const matches = rows.filter(row => [projectTitle(row), row.company, row.contract_number, row.subject]
    .some(text => text?.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase())));
  const folders = attachments.filter(item => item.kind === 'folder');
  const files = attachments.length - folders.length
    + folders.reduce((count, item) => count + item.entries.filter(entry => entry.file).length, 0);
  return <Modal title="选择文件存放项目" onClose={cancel}>
    <div className="modal-body"><p>{attachmentCount(files, folders.length)}待存入，选择对应的项目文件夹。</p>
      {reading && <p role="status">正在读取拖入内容…</p>}
      <Notice>{error}</Notice>
      <input className="target-query" aria-label="查找目标项目" placeholder="搜索主体、编号、项目或单位" value={query} onChange={e => setQuery(e.target.value)} />
      <div className="target-list">{matches.map(row => <button key={row.id} disabled={reading || !row.available}
        type="button" onClick={() => select(row)}><strong>{projectTitle(row)}</strong><small>{row.folder_name}{!row.subject ? ' · 主体待补录' : ''}{row.available ? '' : ' · 目录暂不可访问'}</small></button>)}
        {!matches.length && <p>没有匹配的项目。</p>}</div>
    </div><div className="modal-footer"><button className="btn" onClick={cancel}>取消</button></div>
  </Modal>;
}

export async function copyAttachments(id: ID, attachments: Attachment[], token: string, progress: (text: string) => void) {
  const failures: string[] = [];
  const renamed: string[] = [];
  let fileCount = 0;
  let folderCount = 0;
  for (const [index, item] of attachments.entries()) {
    progress(`正在存入 ${index + 1} / ${attachments.length} · ${item.name}`);
    try {
      const headers = new Headers({
        'Content-Type': 'application/octet-stream', 'X-Workboard-Token': token,
        'X-Workboard-Filename': encodeURIComponent(item.name),
      });
      let body: Blob;
      if (item.kind === 'folder') {
        const payload = folderPayload(item);
        body = payload.body;
        headers.set('X-Workboard-Manifest-Size', String(payload.manifestSize));
      } else {
        body = item.file;
      }
      const url = '/api/records/' + id + (item.kind === 'folder' ? '/folders' : '/files');
      const response = await fetch(url, { method: 'POST', headers, body });
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || '未能存入');
      if (item.kind === 'folder') {
        folderCount += 1;
        fileCount += result.file_count;
      } else {
        fileCount += 1;
      }
      if (result.name !== item.name) {
        const type = item.kind === 'folder' ? '文件夹' : '文件';
        renamed.push(`同名${type}已另存：${item.name} → ${result.name}`);
      }
    } catch (err) { failures.push(`${item.name}：${msg(err)}`); }
  }
  return { fileCount, folderCount, failures, renamed };
}
