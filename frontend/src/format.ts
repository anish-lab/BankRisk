import type { Basis, Decimal } from './api';

const ACRONYMS: Record<string, string> = {
  ev: 'EV',
  ebitda: 'EBITDA',
  ebit: 'EBIT',
  dcf: 'DCF',
  wacc: 'WACC',
  fcff: 'FCFF',
  cfads: 'CFADS',
  dso: 'DSO',
  dio: 'DIO',
  dpo: 'DPO',
  cfo: 'CFO',
  cfi: 'CFI',
  cff: 'CFF',
  fcf: 'FCF',
  ppe: 'PPE',
  rou: 'ROU',
  nwc: 'NWC',
  pat: 'PAT',
  pbt: 'PBT',
  eps: 'EPS',
  raroc: 'RAROC',
  dscr: 'DSCR',
  pd: 'PD',
  lgd: 'LGD',
  ead: 'EAD',
  ecl: 'ECL',
  nii: 'NII',
  nim: 'NIM',
  cof: 'CoF',
  coc: 'CoC',
  bps: 'bps',
  ifrs: 'IFRS',
  basel: 'Basel',
};

export const human = (text: string) =>
  text
    .replaceAll('_', ' ')
    .replace(/^./, (c) => c.toUpperCase())
    .replace(/\b[a-z]+\b/gi, (word) => ACRONYMS[word.toLowerCase()] ?? word);

/** Readable display of a decimal assumption string without mutating underlying precision. */
export function displayAssumptionValue(raw: string, maxFraction = 6): string {
  const m = /^([+-]?\d+)\.(\d+)$/.exec(raw.trim());
  if (!m || m[2].length <= maxFraction) return raw;
  const trimmed = Number(raw).toFixed(maxFraction).replace(/0+$/, '').replace(/\.$/, '');
  return trimmed || raw;
}
export const dateLabel = (date: string) =>
  new Intl.DateTimeFormat('en-GB', {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    timeZone: 'UTC',
  }).format(new Date(date.slice(0, 10) + 'T00:00:00Z'));
export const fiscalYear = (date: string) => `FY${date.slice(0, 4)}`;
export const basisKey = (basis: Basis) =>
  JSON.stringify([basis.scope, basis.standard, basis.currency]);
export const basisLabel = (basis: Basis) =>
  `${human(basis.scope)} · ${basis.standard ?? 'Standard unconfirmed'} · ${basis.currency}`;
export const monetaryScale = (currency: string) => (currency === 'INR' ? 7 : 6);
export const moneyUnit = (currency: string) =>
  currency === 'INR' ? '₹ crore' : `${currency} million`;

// Exact display rounding of Decimal strings. The original value is retained in evidence.
export function formatDecimal(
  value: Decimal | undefined,
  scale = 0,
  digits = 2,
  locale = 'en-IN'
): string {
  if (value == null) return '—';
  const match = /^([+-]?)(\d+)(?:\.(\d*))?(?:[eE]([+-]?\d+))?$/.exec(value);
  if (!match) return value;
  const [, sign, whole, fraction = '', exponent = '0'] = match;
  const power = Number(exponent) - fraction.length - scale + digits;
  if (Math.abs(power) > 1000) return value;
  let magnitude = BigInt(whole + fraction);
  if (power >= 0) magnitude *= 10n ** BigInt(power);
  else {
    const divisor = 10n ** BigInt(-power);
    magnitude = (magnitude + divisor / 2n) / divisor;
  }
  const factor = 10n ** BigInt(digits);
  const integer = new Intl.NumberFormat(locale).format(magnitude / factor);
  const decimals = digits
    ? '.' + String(magnitude % factor).padStart(digits, '0')
    : '';
  return (
    (sign === '-' && BigInt(whole + fraction) !== 0n ? '−' : '') +
    integer +
    decimals
  );
}

export function formatExactAmount(value: Decimal, currency?: string) {
  if (value == null) return '—';
  const parts = /^[+-]?\d+(?:\.(\d*))?(?:[eE]([+-]?\d+))?$/.exec(value);
  if (!parts) return value;
  const digits = Math.max(0, (parts[1]?.length ?? 0) - Number(parts[2] ?? 0));
  if (digits > 100 || Math.abs(Number(parts[2] ?? 0)) > 100) return value;
  return formatDecimal(
    value,
    0,
    digits,
    currency === 'INR' ? 'en-IN' : 'en-US'
  );
}

export function formatRatio(value: Decimal, unit: string) {
  if (value == null) return '—';
  return (
    formatDecimal(value, unit === 'percent' ? -2 : 0) +
    (unit === 'percent' ? '%' : ['ratio', 'multiple'].includes(unit) ? '×' : '')
  );
}
