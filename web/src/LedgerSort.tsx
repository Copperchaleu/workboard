import { isMatter, registrationDateLabel, types, type Entry, type Kind } from './shared';

export type SortField =
  | 'subject' | 'company' | 'title' | 'latest_communication' | 'contract_type'
  | 'date' | 'amount' | 'recovered_amount' | 'sales_name' | 'progress'
  | 'priority' | 'sales' | 'available';

export type LedgerSort = { field: SortField; direction: 'ascending' | 'descending' };
export type LedgerColumn = { field: SortField; label: string; className?: string };

export function ledgerColumns(kind: Kind): LedgerColumn[] {
  const matter = isMatter(kind);
  const columns: LedgerColumn[] = [
    { field: 'subject', label: '主体' },
    { field: 'company', label: '对方单位名称' },
    { field: 'title', label: '项目名称' },
  ];
  if (matter) columns.push({ field: 'latest_communication', label: '最近沟通进展' });
  if (kind === 'contract') columns.push({ field: 'contract_type', label: '合同类型', className: 'align-center' });
  if (!matter) columns.push({
    field: 'date', label: registrationDateLabel(kind), className: 'align-center',
  });
  columns.push({ field: 'amount', label: matter ? '合同金额（万元）' : '金额（万元）', className: 'amount' });
  if (matter) {
    columns.push(
      { field: 'recovered_amount', label: kind === 'collection' ? '回款金额（万元）' : '累计回款（万元）', className: 'amount' },
      kind === 'collection' ? { field: 'sales_name', label: '销售姓名' } : { field: 'progress', label: '完成进度', className: 'align-center' },
      { field: 'priority', label: '优先级', className: 'align-center' },
    );
  } else {
    columns.push({ field: 'sales', label: kind === 'contract' ? '对接人' : '销售人员' },
      { field: 'available', label: '目录状态', className: 'align-center' });
  }
  return columns;
}

const chinese = new Intl.Collator('zh-CN', { numeric: true, sensitivity: 'base' });

function moneyInCents(value: string | null | undefined): bigint | null {
  if (!value || !/^\d+(?:\.\d{1,6})?$/.test(value)) return null;
  const [whole, fraction = ''] = value.split('.');
  // One 万元 contains 1,000,000 cents. The API can return amounts larger
  // than Number can distinguish to the cent.
  return BigInt(whole + fraction.padEnd(6, '0'));
}

function sortValue(row: Entry, field: SortField): string | number | bigint | null {
  switch (field) {
    case 'latest_communication': return row.latest_communication?.event_date || null;
    case 'amount': return moneyInCents(row.amount);
    case 'recovered_amount': return moneyInCents(row.recovered_amount);
    case 'available': return row.available == null ? null : row.available ? 0 : 1;
    case 'progress': return row.progress?.trim() ? Number(row.progress) : null;
    case 'priority': {
      const rank = row.priority?.match(/^优先级([1-4])$/);
      return rank ? Number(rank[1]) : null;
    }
    case 'contract_type': {
      if (!row.contract_type?.trim()) return null;
      const index = types.indexOf(row.contract_type);
      return index === -1 ? types.length + ': ' + row.contract_type : String(index);
    }
    default: return row[field]?.trim() || null;
  }
}

export function sortLedgerRows(rows: Entry[], sort: LedgerSort): Entry[] {
  const byDate = sort.field === 'date' || sort.field === 'latest_communication';
  const direction = sort.direction === 'ascending' ? 1 : -1;
  return rows.map(row => ({ row, value: sortValue(row, sort.field) })).sort((a, b) => {
    if (a.value == null) return b.value == null ? 0 : 1;
    if (b.value == null) return -1;
    if (!byDate && typeof a.value === 'string' && typeof b.value === 'string') {
      return direction * chinese.compare(a.value, b.value);
    }
    // ISO calendar dates are already chronologically ordered as strings.
    if (a.value < b.value) return -direction;
    if (a.value > b.value) return direction;
    return 0;
  }).map(({ row }) => row);
}

export function LedgerSortHeader({ column, sort, onSort }: {
  column: LedgerColumn;
  sort: LedgerSort;
  onSort: (field: SortField) => void;
}) {
  const active = sort.field === column.field;
  const arrow = active ? (sort.direction === 'ascending' ? '↑' : '↓') : '↕';
  return (
    <th scope="col" className={column.className} aria-sort={active ? sort.direction : undefined}>
      <button type="button" className="ledger-sort-button" onClick={() => onSort(column.field)}
        title={`按${column.label}排序`}>
        {column.label}<span className="ledger-sort-indicator" aria-hidden="true">{arrow}</span>
      </button>
    </th>
  );
}
