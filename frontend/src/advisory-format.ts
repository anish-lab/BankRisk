import type { AmountUnit } from './credit-api';
import { displayUnitInfo, formatMoneyScaled, scaleDecimalString } from './credit-api';
import { formatDecimal, formatExactAmount } from './format';
import { dateLabel, human } from './format';
import type { Candidate, Feasibility, Frontier } from './advisory-api';

const scales = new Set(['units', 'thousands', 'millions', 'crores', 'billions']);
const unavailable = 'Unavailable';

export const statusLabels: Record<Feasibility, string> = {
  feasible: 'Feasible', infeasible: 'Infeasible', incomplete: 'Incomplete', invalid: 'Invalid',
};

function amountScale(currency: string, declared: string): AmountUnit | null {
  const scale = declared.trim().replace(new RegExp(`^${currency}\\s+`, 'i'), '').toLowerCase();
  return scales.has(scale) ? scale as AmountUnit : null;
}

export function displayUnit(currency: string, declared: string): string {
  if (declared.toLowerCase() === 'synthetic units') return 'synthetic units';
  const unit = amountScale(currency, declared);
  return unit === 'units' ? `${currency} units` : displayUnitInfo(currency, unit).label;
}

export function money(value: string | null | undefined, currency: string, declared: string) {
  if (value == null || value === '') return unavailable;
  if (declared.toLowerCase() === 'synthetic units') return `${formatDecimal(value, 0, 3, 'en-US').replace(/(\.\d*?[1-9])0+$|\.0+$/, '$1')} units`;
  const unit = amountScale(currency, declared);
  if (unit === 'units') {
    return `${currency} ${formatExactAmount(value, currency)}`;
  }
  return formatMoneyScaled(value, currency, unit);
}

export const percent = (value: string | null | undefined, digits = 2) =>
  value == null ? unavailable : `${formatDecimal(value, -2, digits)}%`;
export const ratio = (value: string | null | undefined) =>
  value == null ? unavailable : `${formatDecimal(value, 0, 2)}×`;
export const decimalInput = (value: string) => value.trim().replace(/^([+-]?)\./, (_point, sign: string) => `${sign}0.`);
export const percentInput = (value: string) => value.trim() ? scaleDecimalString(decimalInput(value), -2) : '';
export const percentEdit = (value: string) => value ? scaleDecimalString(value, 2) : '';
export const pendingJob = (status: string | undefined) => status === 'pending' || status === 'running';
export const canWriteAdvisory = (role: string) => role === 'admin' || role === 'analyst';
export const isPareto = (ordinal: number, frontier: Frontier | null) =>
  frontier?.method === 'pareto' && frontier.candidate_ordinals.includes(ordinal);

// BigInt preserves the scale of fixed-point strings returned by the API.
function combineDecimals(values: (string | null | undefined)[], signs: bigint[]) {
  const parts = values.map((value) => /^([+-]?)(\d+)(?:\.(\d+))?$/.exec(decimalInput(value ?? '')));
  if (parts.some((part) => !part)) return null;
  const scale = Math.max(...parts.map((part) => part?.[3]?.length ?? 0));
  const total = parts.reduce((sum, part, index) =>
    sum + signs[index] * BigInt(part![1] + part![2] + (part![3] ?? '').padEnd(scale, '0')), 0n);
  const digits = (total < 0n ? -total : total).toString().padStart(scale + 1, '0');
  const result = scale ? `${digits.slice(0, -scale)}.${digits.slice(-scale)}`.replace(/\.?0+$/, '') : digits;
  return (total < 0n ? '-' : '') + result;
}

export const decimalDifference = (after: string | null | undefined, before: string | null | undefined) =>
  combineDecimals([after, before], [1n, -1n]);

export const allocationTotal = (allocation: Candidate['allocation']) =>
  allocation ? combineDecimals([allocation.loan, allocation.bond, allocation.equity], [1n, 1n, 1n]) : null;

export function financingApplicability(allocation: Candidate['allocation']) {
  if (!allocation || allocationTotal(allocation) !== '1') return { debt: null, loan: null, equity: null };
  const loan = decimalDifference(allocation.loan, '0') !== '0';
  return { loan, debt: loan || decimalDifference(allocation.bond, '0') !== '0',
    equity: decimalDifference(allocation.equity, '0') !== '0' };
}

export function constraintLabel(identifier: string) {
  const [code, context] = identifier.split('@', 2);
  const name = code.toLowerCase() === 'dscr' ? 'DSCR' : human(code);
  const match = context?.match(/^(.*):(\d{4}-\d{2}-\d{2})$/);
  return match ? `${name} · ${match[1]} · ${dateLabel(match[2])}` : context ? `${name} · ${context}` : name;
}

export function allocationParts(allocation: Candidate['allocation']) {
  return ['loan', 'bond', 'equity'].flatMap((name) => {
    const value = allocation?.[name];
    if (value == null) return [];
    const fraction = Number(value);
    return Number.isFinite(fraction) && fraction > 0 ? [{ name, value, fraction }] : [];
  });
}

export const axes = {
  borrower_or_debt_cost: { label: 'Borrower cost', measure: 'money' },
  bank_raroc: { label: 'Annualized RAROC', measure: 'percent' },
  expected_credit_loss: { label: 'Expected credit loss', measure: 'money' },
  bank_economic_profit: { label: 'Economic profit', measure: 'money' },
} as const;
export type Axis = keyof typeof axes;
export function plotPoints(rows: Candidate[], x: Axis, y: Axis) {
  return rows.flatMap((row) => {
    const a = row[x], b = row[y];
    if (a == null || b == null) return [];
    const parsedX = Number(a), parsedY = Number(b);
    return Number.isFinite(parsedX) && Number.isFinite(parsedY) ? [{ row, x: parsedX, y: parsedY }] : [];
  });
}

export const versionCaption = (editing: number | null, executing: number | null, results: number | null) => ({
  editing: editing == null ? 'New' : `v${editing}`,
  executing: executing == null ? '—' : `v${executing}`,
  results: results == null ? '—' : `v${results}`,
});
