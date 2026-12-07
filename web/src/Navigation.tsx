import { useRef, useState, type KeyboardEvent, type PointerEvent } from 'react';
import { Icon, ledgerKinds, msg, nouns, type NavigationKey } from './shared';

const defaultOrder: NavigationKey[] = ['todos', 'projects', ...ledgerKinds, 'accounts'];

export function navigationLabel(key: NavigationKey) {
  if (key === 'todos') return '我的待办';
  if (key === 'projects') return '项目管理';
  if (key === 'accounts') return '工作账号';
  return nouns[key].label;
}

interface Props {
  active: NavigationKey;
  order?: NavigationKey[];
  ready: boolean;
  close: () => void;
  save: (order: NavigationKey[]) => Promise<void>;
}
interface DropTarget {
  key: NavigationKey;
  edge: 'before' | 'after';
}
interface Drag {
  id: number;
  key: NavigationKey;
  y: number;
  moved: boolean;
}

export default function Navigation({ active, order = defaultOrder, ready, close, save }: Props) {
  const [pendingOrder, setPendingOrder] = useState<NavigationKey[] | null>(null);
  const [drop, setDrop] = useState<DropTarget | null>(null);
  const [dragging, setDragging] = useState<NavigationKey | null>(null);
  const [feedback, setFeedback] = useState<{ text: string; error?: boolean } | null>(null);
  const draggingPointer = useRef<Drag | null>(null);
  const locked = useRef(false);
  const nav = useRef<HTMLElement>(null);
  const items = pendingOrder ?? order;

  function targetAt(x: number, y: number): DropTarget | null {
    const row = document.elementFromPoint(x, y)?.closest<HTMLElement>('[data-nav-key]');
    if (!row || !nav.current?.contains(row)) return null;
    const bounds = row.getBoundingClientRect();
    return { key: row.dataset.navKey as NavigationKey, edge: y < bounds.top + bounds.height / 2 ? 'before' : 'after' };
  }

  async function move(key: NavigationKey, target: DropTarget) {
    if (!ready || locked.current || key === target.key) return;
    const next = items.filter((item) => item !== key);
    next.splice(next.indexOf(target.key) + (target.edge === 'after' ? 1 : 0), 0, key);
    if (next.every((item, index) => item === items[index])) return;
    locked.current = true;
    setPendingOrder(next);
    setFeedback(null);
    try {
      await save(next);
      setFeedback({ text: '导航顺序已保存。' });
    } catch (error) {
      setFeedback({ text: msg(error), error: true });
    } finally {
      locked.current = false;
      setPendingOrder(null);
    }
  }

  function startDrag(key: NavigationKey, event: PointerEvent<HTMLButtonElement>) {
    if (!ready || locked.current || draggingPointer.current || event.button !== 0) return;
    event.currentTarget.setPointerCapture(event.pointerId);
    draggingPointer.current = { id: event.pointerId, key, y: event.clientY, moved: false };
  }

  function trackDrag(event: PointerEvent<HTMLButtonElement>) {
    const drag = draggingPointer.current;
    if (!drag || drag.id !== event.pointerId) return;
    if (!drag.moved && Math.abs(event.clientY - drag.y) < 5) return;
    drag.moved = true;
    setDragging(drag.key);
    setDrop(targetAt(event.clientX, event.clientY));
  }

  function endDrag(event: PointerEvent<HTMLButtonElement>, commit: boolean) {
    const drag = draggingPointer.current;
    if (!drag || drag.id !== event.pointerId) return;
    draggingPointer.current = null;
    setDragging(null);
    setDrop(null);
    const target = commit && drag.moved ? targetAt(event.clientX, event.clientY) : null;
    if (target) void move(drag.key, target);
  }

  function moveWithKey(key: NavigationKey, event: KeyboardEvent<HTMLButtonElement>) {
    if (!ready || locked.current || (event.key !== 'ArrowUp' && event.key !== 'ArrowDown')) return;
    event.preventDefault();
    const up = event.key === 'ArrowUp';
    const target = items[items.indexOf(key) + (up ? -1 : 1)];
    if (!target) return;
    const handle = event.currentTarget;
    void move(key, { key: target, edge: up ? 'before' : 'after' }).then(() => handle.focus());
  }

  return (
    <nav className="navigation" aria-label="业务导航" ref={nav}>
      <div className="nav-label">业务工作区</div>
      {items.map((key) => {
        const label = navigationLabel(key);
        const selected = active === key;
        return (
          <div key={key} className={'nav-item' + (selected ? ' active' : '')} data-nav-key={key}
            data-dragging={key === dragging || undefined} data-drop-edge={drop?.key === key && key !== dragging ? drop.edge : undefined}>
            <button type="button" className="nav-sort-handle" aria-label={'调整' + label + '顺序'}
              aria-keyshortcuts="ArrowUp ArrowDown" title="拖动排序，也可使用上下方向键"
              aria-disabled={!ready || pendingOrder !== null}
              onPointerDown={(event) => startDrag(key, event)} onPointerMove={trackDrag}
              onPointerUp={(event) => endDrag(event, true)} onPointerCancel={(event) => endDrag(event, false)}
              onLostPointerCapture={(event) => endDrag(event, false)} onKeyDown={(event) => moveWithKey(key, event)}>
              <Icon name="grip" size={15} />
            </button>
            <a href={'#' + key} className={'nav-link' + (selected ? ' active' : '')} draggable={false}
              aria-current={selected ? 'page' : undefined} onClick={close}>
              <Icon name={key === 'todos' ? 'checkRing' : key === 'projects' ? 'layers' : key} size={20} />
              {label}
              {selected && <span className="nav-dot" />}
            </a>
          </div>
        );
      })}
      {feedback && <p className={feedback.error ? 'nav-save-error' : 'sr-only'} role={feedback.error ? 'alert' : 'status'}>{feedback.text}</p>}
    </nav>
  );
}
