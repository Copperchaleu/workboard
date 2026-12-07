interface FolderEntry {
  path: string;
  file: File | null;
}

interface FolderAttachment {
  kind: 'folder';
  name: string;
  entries: FolderEntry[];
}

export type Attachment = FolderAttachment | { kind: 'file'; name: string; file: File };

export function selectedFiles(files: Iterable<File>): Attachment[] {
  return Array.from(files, file => ({ kind: 'file', name: file.name, file }));
}

export function attachmentCount(files: number, folders: number) {
  return folders ? folders + ' 个文件夹，共 ' + files + ' 个文件' : files + ' 个文件';
}

function readFile(entry: FileSystemFileEntry) {
  return new Promise<File>((resolve, reject) => entry.file(resolve, reject));
}

async function readDirectory(root: FileSystemDirectoryEntry) {
  const entries: FolderEntry[] = [];
  const directories = [{ parent: root, prefix: '' }];
  while (directories.length) {
    const { parent, prefix } = directories.pop()!;
    const reader = parent.createReader();
    // Browsers can return entries in batches, even for a single directory.
    for (;;) {
      const children = await new Promise<FileSystemEntry[]>((resolve, reject) => reader.readEntries(resolve, reject));
      if (!children.length) break;
      for (const entry of children) {
        const path = prefix + entry.name;
        if (entry.isDirectory) {
          entries.push({ path, file: null });
          directories.push({ parent: entry as FileSystemDirectoryEntry, prefix: path + '/' });
        } else if (entry.isFile) {
          entries.push({ path, file: await readFile(entry as FileSystemFileEntry) });
        } else {
          throw new Error('无法识别文件夹内的项目。');
        }
      }
    }
  }
  return entries;
}

export async function droppedAttachments(data: DataTransfer): Promise<Attachment[]> {
  // Capture entries and File handles synchronously, while the drop event can still read them.
  const items = Array.from(data.items ?? []).filter(item => item.kind === 'file');
  const roots = items.flatMap(item => {
    const entry = item.webkitGetAsEntry?.();
    const root = entry?.isDirectory ? entry : item.getAsFile() ?? entry;
    return root ? [root] : [];
  });
  if (!roots.length) return selectedFiles(data.files);

  const attachments: Attachment[] = [];
  for (const root of roots) {
    try {
      if (root instanceof File) {
        attachments.push({ kind: 'file', name: root.name, file: root });
      } else if (root.isDirectory) {
        const entries = await readDirectory(root as FileSystemDirectoryEntry);
        attachments.push({ kind: 'folder', name: root.name, entries });
      } else if (root.isFile) {
        const file = await readFile(root as FileSystemFileEntry);
        attachments.push({ kind: 'file', name: root.name, file });
      }
    } catch {
      throw new Error('无法读取“' + root.name + '”，请检查是否可访问后重新拖入。');
    }
  }
  return attachments;
}

export function folderPayload(folder: FolderAttachment) {
  const manifest = new Blob([JSON.stringify(folder.entries.map(({ path, file }) => ({
    path,
    size: file?.size ?? null,
  })))]);
  const parts: Blob[] = [manifest];
  for (const { file } of folder.entries) {
    if (file) parts.push(file);
  }
  return { body: new Blob(parts), manifestSize: manifest.size };
}
