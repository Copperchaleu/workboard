import { useEffect, useId, useRef, useState, type ComponentProps, type ReactNode } from 'react';

export type Kind = 'contract' | 'archive' | 'collection' | 'litigation';
export type NavigationKey = 'todos' | 'projects' | 'accounts' | Kind;
export const ledgerKinds: readonly Kind[] = ['contract', 'archive', 'collection', 'litigation'];
export type MatterKind = 'collection' | 'litigation';
export const isMatter = (kind: Kind): kind is MatterKind => kind === 'collection' || kind === 'litigation';
export type ID = number | string;
export const types = ['采购合同', '销售合同', '其他合同'];
export function registrationDateLabel(kind: Kind) {
  if (kind === 'contract') return '审核日期';
  if (kind === 'archive') return '合同生效日期';
  return '立项日期';
}
export interface MatterRegistration {
  sales_name?: string;
  sales_contact?: string;
  client_name?: string;
  client_contact?: string;
  court_name?: string;
  court_contact_name?: string;
  court_contact?: string;
  hearing_date?: string | null;
}
export interface EntryData extends MatterRegistration {
  kind: Kind;
  subject?: string | null;
  date: string;
  contract_type: string | null;
  contract_number: string;
  company: string;
  title: string;
  amount: string | null;
  sales: string;
  progress?: string;
  priority?: string;
}
export interface MatterEvent {
  id: ID;
  event_date: string;
  note: string;
  payment: string | null;
  promise_date?: string | null;
}
export interface EntryFile {
  id: ID;
  name: string;
  relative_path: string;
  size?: number;
  available: boolean;
}
export interface Entry extends EntryData {
  id: ID;
  folder_name: string;
  path: string;
  available: boolean;
  file_count: number;
  issue?: string | null;
  files?: EntryFile[];
  matched_files?: string[];
  timeline?: MatterEvent[];
  recovered_amount?: string;
  latest_communication?: Pick<MatterEvent, 'event_date' | 'note'> | null;
  managed_project?: { id: number; title: string };
}
export function projectTitle(project: Pick<EntryData, 'title' | 'contract_number'> & Partial<Pick<EntryData, 'contract_type'>>) {
  return project.title || project.contract_type || project.contract_number || '未命名项目';
}
export interface Settings {
  workspace: string | null;
  subjects: string[];
  navigation_order?: NavigationKey[];
  contract_types?: string[];
  backup_dir: string;
  backup_time: string;
  backup_keep: number;
  last_backup: string | null;
  backup_error: string | null;
  token: string;
}
export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}
export async function api<T>(
  path: string,
  options: { method?: string; data?: unknown; token?: string; signal?: AbortSignal } = {},
): Promise<T> {
  let response: Response;
  try {
    response = await fetch('/api' + path, {
      method: options.method ?? (options.data !== undefined ? 'POST' : 'GET'),
      signal: options.signal,
      headers: {
        ...(options.data !== undefined ? { 'Content-Type': 'application/json' } : {}),
        ...(options.token ? { 'X-Workboard-Token': options.token } : {}),
      },
      ...(options.data !== undefined ? { body: JSON.stringify(options.data) } : {}),
    });
  } catch (reason) {
    if (options.signal?.aborted) throw reason;
    throw new Error('无法连接本机工作台服务，请检查服务是否正在运行并重试。');
  }
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = body?.detail;
    throw new ApiError(
      response.status,
      typeof detail === 'string'
        ? detail
        : Array.isArray(detail)
          ? detail.map((x) => x.msg).join('、')
          : '操作失败，请重试（' + response.status + '）。',
    );
  }
  return body as T;
}
export const msg = (err: unknown) => (err instanceof Error ? err.message : String(err));
export function localDate(date = new Date()) {
  return [
    date.getFullYear(),
    String(date.getMonth() + 1).padStart(2, '0'),
    String(date.getDate()).padStart(2, '0'),
  ].join('-');
}

function DatePlaceholder() {
  const [today, setToday] = useState(() => new Date());
  useEffect(() => {
    let timer: number;
    function update() {
      window.clearTimeout(timer);
      const now = new Date();
      setToday(now);
      const midnight = new Date(now);
      midnight.setHours(24, 0, 0, 0);
      timer = window.setTimeout(update, midnight.getTime() - now.getTime());
    }
    update();
    window.addEventListener('focus', update);
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener('focus', update);
    };
  }, []);
  return (
    <span className="date-input-placeholder" aria-hidden="true">
      {today.getFullYear()}/{today.getMonth() + 1}/{today.getDate()}
    </span>
  );
}

export function DateInput({ value, ...props }: Omit<ComponentProps<'input'>, 'type' | 'placeholder' | 'value'> & {
  value: string;
}) {
  return (
    <span className="date-input">
      <input {...props} type="date" value={value} />
      {value === '' && <DatePlaceholder />}
    </span>
  );
}

export const nouns = {
  contract: { label: '合同审核', create: '新建合同审核', short: '合同', record: '审核记录' },
  archive: { label: '档案库', create: '新建档案', short: '档案', record: '档案记录' },
  collection: { label: '法务催款', create: '新建催款项目', short: '催款', record: '催款项目' },
  litigation: { label: '诉讼仲裁', create: '新建诉讼仲裁项目', short: '诉讼仲裁', record: '诉讼仲裁项目' },
};
const shapes = {
  grip: <path strokeWidth="3" strokeLinecap="round" d="M9 5h.01M15 5h.01M9 12h.01M15 12h.01M9 19h.01M15 19h.01" />,
  collection: <><rect x="3" y="5" width="18" height="14" rx="2"/><path d="m4 7 8 6 8-6M6 16h4"/></>,
  litigation: <><path d="M12 3v17M6 21h12M4 6h16M6 6l-3 7h6zM18 6l-3 7h6z"/><path d="M3 13a3 3 0 0 0 6 0m6 0a3 3 0 0 0 6 0"/></>,
  contract: (
    <>
      <path d="M5 3h10l4 4v5M5 3v18h7M14 3v5h5M8 11h5M8 15h3" />
      <path d="m14 17 5-5 2 2-5 5-3 1z" />
    </>
  ),
  archive: (
    <>
      <rect x="3" y="4" width="18" height="5" rx="1.3" />
      <path d="M5 9v11h14V9M10 13h4" />
    </>
  ),
  folder: <path d="M3 7V5a1 1 0 0 1 1-1h5l2 2h9a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V7z" />,
  folderOpen: (
    <>
      <path d="M3 18V6a1 1 0 0 1 1-1h5l2 2h8v3M3 19l3-9h15l-3 9H3z" />
    </>
  ),
  settings: (
    <>
      <path d="m10 3-.5 2-2 .9-2-.5-2 3.2L5 10v3.8l-1.5 1.4 2 3.3 2-.6 2 .9.5 2.2h4l.5-2.2 2-.9 2 .6 2-3.3-1.5-1.4V10l1.5-1.4-2-3.2-2 .5-2-.9-.5-2z" />
      <circle cx="12" cy="12" r="3" />
    </>
  ),
  dash: (
    <>
      <rect x="3" y="3" width="7" height="7" rx="1.4" />
      <rect x="14" y="3" width="7" height="7" rx="1.4" />
      <rect x="3" y="14" width="7" height="7" rx="1.4" />
      <rect x="14" y="14" width="7" height="7" rx="1.4" />
    </>
  ),
  plus: <path d="M12 5v14M5 12h14" />,
  search: (
    <>
      <circle cx="10" cy="10" r="6.5" />
      <path d="m15 15 5 5" />
    </>
  ),
  filter: (
    <>
      <path d="M3 7h8m4 0h6M3 17h3m4 0h11" />
      <circle cx="13" cy="7" r="2" />
      <circle cx="8" cy="17" r="2" />
    </>
  ),
  refresh: (
    <>
      <path d="M20 4v5h-5M4 20v-5h5" />
      <path d="M5 8a8 8 0 0 1 13-3l2 4M4 15l2 4a8 8 0 0 0 13-3" />
    </>
  ),
  calendar: (
    <>
      <rect x="3.5" y="5" width="17" height="16" rx="2" />
      <path d="M7.5 3v4M16.5 3v4M3.5 10h17M8 14h3" />
    </>
  ),
  qrCode: (
    <>
      <path d="M3 3h6v6H3zM15 3h6v6h-6zM3 15h6v6H3zM15 15h3v3h3v3h-6v-3" />
      <path d="M6 6h.01M18 6h.01M6 18h.01M21 13v2M13 12v2M17 12h1" />
    </>
  ),
  accounts: (
    <>
      <circle cx="8" cy="9" r="4.5" />
      <path d="m11.5 12.5 8 8m-2-2 2.5-2.5m-5.5-.5 2.5-2.5" />
    </>
  ),
  eye: (
    <>
      <path d="M2 12s3.5-6 10-6 10 6 10 6-3.5 6-10 6-10-6-10-6Z" />
      <circle cx="12" cy="12" r="2.5" />
    </>
  ),
  eyeOff: (
    <path d="m3 3 18 18M9.4 6.4a10 10 0 0 1 2.6-.4c6.5 0 10 6 10 6a15 15 0 0 1-3.2 3.6M15.2 17.5a10 10 0 0 1-3.2.5c-6.5 0-10-6-10-6a14 14 0 0 1 4.2-4.2" />
  ),
  docs: (
    <>
      <path d="M6 3h9l4 4v13H6zM14 3v5h5M9 12h7M9 16h5" />
    </>
  ),
  files: (
    <>
      <path d="M8 3h9l3 3v12H8zM15 3v5h5M4 7v14h12M11 12h6" />
    </>
  ),
  check: <path d="m5 12 4 4L19 6" />,
  checkRing: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="m8 12 3 3 5-6" />
    </>
  ),
  close: <path d="m6 6 12 12M18 6 6 18" />,
  chevron: <path d="m9 5 7 7-7 7" />,
  down: <path d="m6 9 6 6 6-6" />,
  arrow: <path d="M4 12h15m-6-6 6 6-6 6" />,
  open: (
    <>
      <path d="M14 4h6v6m0-6-9 9" />
      <path d="M10 5H5v14h14v-5" />
    </>
  ),
  disk: (
    <>
      <path d="m5 5-3 10v4h20v-4L19 5zM2 15h20M16 17h3" />
    </>
  ),
  info: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="M12 11v5M12 7v.4" />
    </>
  ),
  edit: (
    <>
      <path d="m4 15 11-11 4 4L8 19l-5 1zM13 6l4 4" />
    </>
  ),
  clock: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="M12 6v6l4 2" />
    </>
  ),
  backup: (
    <>
      <path d="M4 9a8 8 0 1 1 0 6M3 4v5h5" />
      <path d="M12 8v5l3 2" />
    </>
  ),
  pin: (
    <>
      <path d="M5 9a7 7 0 1 1 14 0c0 5-7 12-7 12S5 14 5 9z" />
      <circle cx="12" cy="9" r="2" />
    </>
  ),
  menu: <path d="M3 6h18M3 12h18M3 18h18" />,
  layers: (
    <>
      <path d="m12 3 9 5-9 5-9-5 9-5zM3 12l9 5 9-5M3 16l9 5 9-5" />
    </>
  ),
};
export type IconName = keyof typeof shapes;
export function Icon({ name, size = 18 }: { name: IconName; size?: number }) {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 24 24"
      width={size}
      height={size}
      fill="none"
      stroke="currentColor"
      strokeWidth="1.65"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      {shapes[name]}
    </svg>
  );
}
export function Notice({ children, positive = false }: { children: ReactNode; positive?: boolean }) {
  if (!children) return null;
  return (
    <div className={'notice ' + (positive ? 'positive' : '')} role={positive ? 'status' : 'alert'}>
      <Icon name={positive ? 'checkRing' : 'info'} />
      <span>{children}</span>
    </div>
  );
}
let openModalCount = 0;
let overflowBeforeModals = '';

export function Modal({
  title,
  onClose,
  children,
  wide = false,
  locked = false,
  className = '',
}: {
  title: string;
  onClose: () => void;
  children: ReactNode;
  wide?: boolean;
  locked?: boolean;
  className?: string;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  useEffect(() => {
    const dialog = ref.current;
    const previous = document.activeElement as HTMLElement | null;
    dialog?.showModal();
    if (openModalCount++ === 0) {
      overflowBeforeModals = document.body.style.overflow;
      document.body.style.overflow = 'hidden';
    }
    return () => {
      dialog?.close();
      if (--openModalCount === 0) document.body.style.overflow = overflowBeforeModals;
      previous?.focus();
    };
  }, []);
  return (
    <dialog
      className={['modal', wide && 'wide', className].filter(Boolean).join(' ')}
      ref={ref}
      aria-labelledby={titleId}
      onCancel={(e) => {
        e.preventDefault();
        e.stopPropagation();
        if (!locked) onClose();
      }}
    >
      <div className="modal-heading">
        <h2 id={titleId}>{title}</h2>
        <button type="button" disabled={locked} className="icon-btn" onClick={onClose} aria-label="关闭">
          <Icon name="close" />
        </button>
      </div>
      {children}
    </dialog>
  );
}
export function Field({
  label,
  children,
  optional = false,
  full = false,
}: {
  label: string;
  children: ReactNode;
  optional?: boolean;
  full?: boolean;
}) {
  return (
    <label className={'field ' + (full ? 'full' : '')}>
      <span>
        {label}
        {optional && <small>选填</small>}
      </span>
      {children}
    </label>
  );
}
export function Status({ available }: { available: boolean }) {
  return (
    <span className={'status ' + (available ? '' : 'offline')}>
      <i />
      {available ? '可访问' : '待定位'}
    </span>
  );
}
export async function chooseDir(token: string) {
  return (await api<{ path: string | null }>('/pick-directory', { data: {}, token })).path;
}
export function bytes(size?: number) {
  if (size === undefined || size === null) return '—';
  if (size < 1024) return size + ' B';
  if (size < 1024 * 1024) return (size / 1024).toFixed(1) + ' KB';
  return (size / 1024 / 1024).toFixed(1) + ' MB';
}
