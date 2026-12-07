export const optionLabels = { subject: '主体', platform: '平台', category: '分类' } as const;
export type OptionKind = keyof typeof optionLabels;
export const optionKinds: OptionKind[] = ['subject', 'platform', 'category'];
export const statuses = { incomplete: '待补录', pending: '待核验', verified: '已核验' } as const;
export type AccountStatus = keyof typeof statuses;
export type SecretField = 'password' | 'pin';
export interface AccountOption {
  id: number;
  name: string;
  website: string;
  mobile_entry: string;
}
export type AccountOptions = Record<OptionKind, AccountOption[]>;
export interface AccountPath {
  id: string;
  channel: 'self' | 'agent';
  identity: string;
  method: string;
  username: string;
  agent_name: string;
  contact_name: string;
  contact_info: string;
  notes: string;
  has_password: boolean;
  has_pin: boolean;
}
export interface WorkAccount {
  id: number;
  title: string;
  subject_id: number | null;
  platform_id: number | null;
  category_id: number | null;
  purpose: string;
  contact_name: string;
  contact_info: string;
  notes: string;
  status: AccountStatus;
  paths: AccountPath[];
}
export interface AccountsData { accounts: WorkAccount[]; options: AccountOptions }
export const accountRoot = '/work-accounts';
export const channelLabels = { self: '自行办理', agent: '代理办理' } as const;
export const secretLabels = { password: '密码', pin: 'PIN' } as const;
export function assignedOption(account: WorkAccount, options: AccountOptions, kind: OptionKind) {
  return options[kind].find(option => option.id === account[`${kind}_id`]);
}

export function websiteHref(value?: string): string | undefined {
  if (!value || !/^https?:\/\//i.test(value)) return undefined;
  try {
    const parsed = new URL(value);
    return parsed.protocol === 'https:' || parsed.protocol === 'http:' ? parsed.href : undefined;
  } catch { return undefined; }
}
