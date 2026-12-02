import { useState } from 'react';
import { api, Modal, msg, Notice, type Entry, type ID } from './shared';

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
    <div className="modal-body"><p>从台账中删除“{row.title}”？本地文件夹和原件将保留。</p>
      <p className="hint">主体　{row.subject || '待补录'}</p>
      <div className="path">{row.path}</div><Notice>{error}</Notice></div>
    <div className="modal-footer"><button className="btn" onClick={cancel} disabled={busy}>取消</button>
      <button className="btn delete-confirm" onClick={remove} disabled={busy}>{busy ? '正在删除…' : '确认删除记录'}</button></div>
  </Modal>;
}

export function ChooseDestination({ files, rows, cancel, select }: {
  files: File[]; rows: Entry[]; cancel: () => void; select: (row: Entry) => void;
}) {
  const [query, setQuery] = useState('');
  const matches = rows.filter(row => [row.title, row.company, row.contract_number, row.subject]
    .some(text => text?.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase())));
  return <Modal title="选择文件存放项目" onClose={cancel}>
    <div className="modal-body"><p>{files.length} 个文件待存入，选择对应的项目文件夹。</p>
      <input className="target-query" aria-label="查找目标项目" placeholder="搜索主体、编号、项目或单位" value={query} onChange={e => setQuery(e.target.value)} />
      <div className="target-list">{matches.map(row => <button key={row.id} disabled={!row.available}
        type="button" onClick={() => select(row)}><strong>{row.title}</strong><small>{row.folder_name}{!row.subject ? ' · 主体待补录' : ''}{row.available ? '' : ' · 目录暂不可访问'}</small></button>)}
        {!matches.length && <p>没有匹配的项目。</p>}</div>
    </div><div className="modal-footer"><button className="btn" onClick={cancel}>取消</button></div>
  </Modal>;
}

export async function copyFiles(id: ID, files: File[], token: string, progress: (text: string) => void) {
  const failures: string[] = [];
  const renamed: string[] = [];
  for (const [index, file] of files.entries()) {
    progress(`正在存入 ${index + 1} / ${files.length} · ${file.name}`);
    try {
      const response = await fetch('/api/records/' + id + '/files', {
        method: 'POST', headers: {
          'Content-Type': 'application/octet-stream', 'X-Workboard-Token': token,
          'X-Workboard-Filename': encodeURIComponent(file.name),
        }, body: file,
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || '未能存入文件');
      if (result.name !== file.name) renamed.push(`${file.name} → ${result.name}`);
    } catch (err) { failures.push(`${file.name}：${msg(err)}`); }
  }
  return { count: files.length - failures.length, failures, renamed };
}

export function droppedFiles(data: DataTransfer): File[] {
  const items = Array.from(data.items || []).filter(item => item.kind === 'file');
  if (!items.length) return Array.from(data.files);
  return items.flatMap(item => {
    if (item.webkitGetAsEntry?.()?.isDirectory) return [];
    const file = item.getAsFile();
    return file ? [file] : [];
  });
}
