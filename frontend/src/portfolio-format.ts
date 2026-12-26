import type { AmountUnit } from './credit-api';
import { displayUnitInfo, scaleDecimalString } from './credit-api';
import { formatDecimal, formatExactAmount, human } from './format';
import type {
  CandidateFeasibility,
  Frontier,
  LossCoverage,
  MonetaryBasis,
  OptimizationCandidate,
  PortfolioSlice,
  PortfolioRunHeader,
  ScenarioRank,
} from './portfolio-api';

const UNAVAILABLE = 'Unavailable';
const SUPPORTED_SCALES = new Set<AmountUnit>(['units', 'thousands', 'millions', 'crores', 'billions']);

export const KIND_LABELS = {
  assessment: 'Portfolio assessment',
  stress: 'Stress testing',
  sensitivity: 'Sensitivity sweep',
  optimization: 'Allocation optimization',
} as const;

export const CANDIDATE_LABELS: Record<CandidateFeasibility, string> = {
  feasible: 'Feasible',
  infeasible: 'Infeasible',
  incomplete: 'Incomplete',
  invalid: 'Invalid',
};

export function normalizeScale(scale: string | null | undefined): AmountUnit | 'lakhs' | null {
  const cleaned = (scale ?? '').trim().toLowerCase();
  if (cleaned === 'thousand') return 'thousands';
  if (cleaned === 'million') return 'millions';
  if (cleaned === 'crore') return 'crores';
  if (cleaned === 'billion') return 'billions';
  if (cleaned === 'lakh' || cleaned === 'lakhs') return 'lakhs';
  if (cleaned === 'unit' || cleaned === 'exact') return 'units';
  return SUPPORTED_SCALES.has(cleaned as AmountUnit) ? (cleaned as AmountUnit) : null;
}

function portfolioDisplayUnit(currency: string, unit: AmountUnit | 'lakhs') {
  if (unit === 'units') {
    return { prefix: `${currency} `, suffix: '', locale: currency === 'INR' ? 'en-IN' : 'en-US', label: `${currency} units`, powerShift: 0 };
  }
  if (unit === 'lakhs') {
    return currency.toUpperCase() === 'INR'
      ? { ...displayUnitInfo(currency, 'crores'), powerShift: -2 }
      : { prefix: `${currency} `, suffix: ' lakh', locale: 'en-US', label: `${currency} lakh`, powerShift: 0 };
  }
  return displayUnitInfo(currency, unit);
}

export function portfolioUnitLabel(basis: MonetaryBasis | null | undefined): string {
  if (!basis) return 'Unit unavailable';
  const unit = normalizeScale(basis.scale);
  if (!unit) return `${basis.currency} (${basis.scale || 'unit unknown'})`;
  return portfolioDisplayUnit(basis.currency, unit).label;
}

/**
 * Formats an exact Decimal string according to the declared currency & monetary scale.
 * INR scales convert accurately to ₹ crore; non-INR uses declared scale; null stays Unavailable.
 */
export function portfolioMoney(
  value: string | null | undefined,
  basis: MonetaryBasis | null | undefined,
  digits = 2
): string {
  if (value == null || value.trim() === '') return UNAVAILABLE;
  if (!basis) return formatExactAmount(value);
  const unit = normalizeScale(basis.scale);
  if (!unit) {
    return `${basis.currency} ${formatExactAmount(value, basis.currency)} (unit unknown${basis.scale ? `: ${basis.scale}` : ''})`;
  }
  const info = portfolioDisplayUnit(basis.currency, unit);
  const shifted = scaleDecimalString(value, info.powerShift);
  return `${info.prefix}${formatDecimal(shifted, 0, digits, info.locale)}${info.suffix}`;
}

/** Exact decimal-string conversion between declared scale and crore display input (no float drift). */
export function toDisplayAmountInput(value: string, basis: MonetaryBasis): string {
  const unit = normalizeScale(basis.scale);
  if (!unit || !value.trim()) return value;
  const info = portfolioDisplayUnit(basis.currency, unit);
  return info.powerShift === 0 ? value : scaleDecimalString(value, info.powerShift);
}

export function fromDisplayAmountInput(displayValue: string, basis: MonetaryBasis): string {
  const unit = normalizeScale(basis.scale);
  if (!unit || !displayValue.trim()) return displayValue;
  const info = portfolioDisplayUnit(basis.currency, unit);
  return info.powerShift === 0 ? displayValue : scaleDecimalString(displayValue, -info.powerShift);
}

export function portfolioPercent(value: string | null | undefined, digits = 2): string {
  if (value == null || value.trim() === '') return UNAVAILABLE;
  return `${formatDecimal(value, -2, digits, 'en-US')}%`;
}

export function portfolioShare(value: string | null | undefined, digits = 2): string {
  return portfolioPercent(value, digits);
}

export function percentagePoints(value: string | null | undefined, digits = 2): string {
  return value == null ? UNAVAILABLE : `${formatDecimal(value, -2, digits, 'en-US')} pp`;
}

export function securityExposure(slice: Pick<PortfolioSlice, 'groups'>) {
  const groups = slice.groups.security ?? [];
  const secured = groups.find((group) => group.category === 'secured');
  const unclassified = groups.find((group) => !group.category?.trim());
  return {
    secured: secured ? secured.exposure.ead : groups.length && !unclassified ? '0' : null,
    unclassified: unclassified?.exposure.ead ?? null,
    hasUnclassified: Boolean(unclassified),
  };
}

function checkLabel(code: string) {
  const labels: Record<string, string> = {
    lending_budget: 'Lending budget',
    minimum_deployment: 'Minimum deployment',
    required_stress_evidence: 'Required stressed loss evidence',
  };
  return labels[code] ?? human(code.replaceAll('-', '_'));
}

export function candidateReview(candidate: Pick<OptimizationCandidate, 'checks' | 'binding' | 'missing' | 'affordability'>) {
  const result = { breached: [] as string[], binding: [] as string[], missing: [] as string[] };
  const represented = new Set<string>();
  for (const check of candidate.checks) {
    const label = `${checkLabel(check.code)}${check.scenario ? ` · ${check.scenario}` : ''}`;
    if (check.status === 'breached') result.breached.push(label);
    if (['satisfied', 'within_limit'].includes(check.status) && candidate.binding.includes(check.code)) result.binding.push(label);
    if (check.status === 'incomplete') {
      result.missing.push(label);
      represented.add(`constraint:${check.code}`);
    }
  }
  for (const check of candidate.affordability) {
    if (check.status === 'breached') result.breached.push(`Affordability · ${check.borrower_id}`);
  }
  for (const entry of candidate.missing) {
    if (represented.has(entry)) continue;
    const [kind, ...parts] = entry.split(':');
    const name = parts.join(':');
    if (kind === 'credit') result.missing.push(`Credit evidence · ${name}`);
    else if (kind === 'invalid_stress') result.missing.push(`Required stress invalid · ${name}`);
    else result.missing.push(name ? `${checkLabel(kind)} · ${checkLabel(name)}` : checkLabel(kind));
  }
  return result;
}

export function optimizationPlotPoints(candidates: OptimizationCandidate[]) {
  return candidates.flatMap((candidate) => {
    const loss = candidate.total?.risk.expected_loss;
    const profit = candidate.total?.profitability.risk_adjusted_profit;
    if (loss == null || profit == null || !Number.isFinite(Number(loss)) || !Number.isFinite(Number(profit))) return [];
    return [{ ordinal: candidate.ordinal, status: candidate.status, loss, profit }];
  });
}

export function portfolioRatio(value: string | null | undefined, digits = 2): string {
  if (value == null || value.trim() === '') return UNAVAILABLE;
  return `${formatDecimal(value, 0, digits, 'en-US')}×`;
}

export function portfolioHhi(value: string | null | undefined, scale: '0_to_1' | '0_to_10000' = '0_to_1'): string {
  if (value == null || value.trim() === '') return UNAVAILABLE;
  return scale === '0_to_1'
    ? formatDecimal(value, 0, 2, 'en-US')
    : formatDecimal(value, 0, 0, 'en-US');
}

export function portfolioEffectiveCount(value: string | null | undefined): string {
  if (value == null || value.trim() === '') return UNAVAILABLE;
  return formatDecimal(value, 0, 2, 'en-US');
}

/**
 * Explicitly distinguishes complete portfolio EL from partial known loss.
 * Never displays unavailable expected_loss as zero.
 */
export function lossStatusSummary(risk: LossCoverage | null | undefined, basis: MonetaryBasis | null | undefined): {
  complete: boolean;
  headline: string;
  badge: string;
  detail: string;
} {
  if (!risk) {
    return { complete: false, headline: UNAVAILABLE, badge: 'Unavailable', detail: 'No risk coverage data.' };
  }
  const coverageText = risk.coverage == null ? UNAVAILABLE : portfolioPercent(risk.coverage, 1);
  if (risk.expected_loss != null) {
    return {
      complete: true,
      headline: portfolioMoney(risk.expected_loss, basis),
      badge: 'Complete loss',
      detail: `${coverageText} EAD covered`,
    };
  }
  return {
    complete: false,
    headline: UNAVAILABLE,
    badge: risk.known_loss != null ? 'Partial known loss only' : 'Unavailable',
    detail:
      risk.known_loss != null
        ? `Known EL: ${portfolioMoney(risk.known_loss, basis)} (${coverageText} EAD covered; ${risk.uncovered_facility_ids.length} uncovered)`
        : `${coverageText} EAD covered; missing compatible risk evidence`,
  };
}

export function portfolioVersionCaption(
  editing: number | null,
  executing: number | null,
  displayed: number | null
): { editing: string; executing: string; results: string; mismatched: boolean } {
  const mismatched = editing != null && displayed != null && editing !== displayed;
  return {
    editing: editing == null ? 'New' : `v${editing}`,
    executing: executing == null ? '—' : `v${executing}`,
    results: displayed == null ? '—' : `v${displayed}`,
    mismatched,
  };
}

export function isStalePortfolioRun(
  run: Pick<PortfolioRunHeader, 'config_version_id'> | null | undefined,
  activeVersionId: string | null | undefined
): boolean {
  return Boolean(run && activeVersionId && run.config_version_id !== activeVersionId);
}

/** Reads backend-provided Pareto frontier membership; never computes dominance in JS. */
export function isFrontierOrdinal(ordinal: number, frontiers: Frontier[] | null | undefined): boolean {
  if (!frontiers?.length) return false;
  return frontiers.some((f) => f.ordinals.includes(ordinal));
}

export function canWritePortfolio(role: string, ownerId: string | null, userId: string): boolean {
  if (role === 'admin') return true;
  if (role === 'analyst') return ownerId === null || ownerId === userId;
  return false;
}

export function canViewPortfolio(role: string, ownerId: string | null, userId: string): boolean {
  if (role === 'admin') return true;
  return ownerId !== null && ownerId === userId;
}

export function pendingJob(status: string | undefined): boolean {
  return status === 'pending' || status === 'running';
}

export function formatCategory(category: string | null | undefined): string {
  if (category == null || category.trim() === '') return 'Unknown / unclassified';
  return category;
}

/** Strictly excludes unavailable/incomplete scenarios from ranked order. */
export function rankStatusLabel(ranking: ScenarioRank, scenarioName: string): {
  rank: number | null;
  value: string | null;
  excluded: boolean;
} {
  const idx = ranking.ranked_best_first.findIndex(([name]) => name === scenarioName);
  if (idx >= 0) {
    return { rank: idx + 1, value: ranking.ranked_best_first[idx][1], excluded: false };
  }
  return { rank: null, value: null, excluded: ranking.unavailable.includes(scenarioName) };
}

export function portfolioMemoApplicability(run: Pick<PortfolioRunHeader, 'kind' | 'status' | 'truncated'> | null) {
  if (!run) {
    return {
      ready: false,
      label: 'No run selected',
      scopeNote: 'Select an immutable completed run to generate a memorandum.',
      includesStress: false,
      includesOptimization: false,
    };
  }
  const statusText = human(run.status);
  const truncNote = run.truncated ? ' · Search truncated at limit' : '';
  return {
    ready: true,
    label: `${KIND_LABELS[run.kind]} · ${statusText}${truncNote}`,
    scopeNote: `Single-run memorandum bound to immutable ${run.kind} execution (${statusText}).`,
    includesStress: run.kind === 'stress' || run.kind === 'sensitivity',
    includesOptimization: run.kind === 'optimization',
  };
}

export function clampBarPercent(value: string | null | undefined): number {
  if (value == null || value.trim() === '') return 0;
  const parsed = Number(value);
  if (!Number.isFinite(parsed) || parsed <= 0) return 0;
  return Math.min(100, parsed * 100);
}

export function formatDecimalCompact(value: string | null | undefined, digits = 2): string {
  if (value == null || value.trim() === '') return UNAVAILABLE;
  return formatDecimal(value, 0, digits, 'en-US');
}
