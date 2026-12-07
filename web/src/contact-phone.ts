export function isPhoneContactField(field: string) {
  return field === 'sales_contact' || field === 'client_contact' || field === 'court_contact';
}

export function dialNumbers(contact: string) {
  // Keep separators inside one number and leave notes, email addresses, and other numbers separate.
  const candidates = contact.normalize('NFKC').matchAll(
    /(?<![\w@.+*#-])\+?[\d(][\d() \t-]*[\d)](?![\w@.+*#-])/g,
  );
  const numbers = new Set<string>();
  for (const [candidate] of candidates) {
    const number = candidate.replace(/[() \t-]/g, '');
    if (/^\+?\d{7,15}$/.test(number)) numbers.add(number);
  }
  return [...numbers];
}
