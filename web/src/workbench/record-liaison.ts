import type { RecordItem } from './types';

export function recordLiaisonNames(record?: Pick<RecordItem, 'sales_name' | 'sales'>): string[] {
  const names = [record?.sales_name?.trim(), record?.sales?.trim()];
  return [...new Set(names.filter((name): name is string => Boolean(name)))];
}

export function recordLiaisonFields(name: string, initialName: string | undefined, matter: boolean) {
  const liaison = name.trim();
  // Omitting both fields preserves different names stored by older versions.
  if (liaison === initialName) return {};
  return matter ? {sales:liaison, sales_name:liaison} : {sales:liaison};
}
