import { request } from './api';
import type { Decimal, Page } from './api';

export type AmountUnit = 'units' | 'thousands' | 'millions' | 'crores' | 'billions';

export type InputProvenance =
  | 'sourced_contractual'
  | 'hypothetical_assumption'
  | 'user_supplied';

export type CreditInput = {
  value: Decimal;
  methodology: string;
  source_reference?: string | null;
  provenance: InputProvenance;
};

export type CreditConfigVersion = {
  id: string;
  config_id: string;
  version: number;
  supersedes_id: string | null;
  config_sha256: string;
  analysis_run_id: string | null;
  forecast_run_id: string | null;
  thresholds: Record<string, unknown>;
  existing_debt_schedule: Record<string, unknown>;
  proposed_loan: Record<string, unknown> | null;
  covenants: Record<string, unknown>;
  risk_and_collateral: Record<string, unknown>;
  economics: Record<string, unknown>;
  scenarios: Array<{ name: string }>;
  amount_unit?: AmountUnit;
  change_reason: string;
  created_by: string | null;
  created_at: string;
};

export type CreditConfig = {
  id: string;
  company_id: string;
  name: string;
  scope: 'consolidated' | 'standalone';
  standard: string | null;
  currency: string;
  period_end: string;
  current_version: number;
  created_by: string | null;
  created_at: string;
  versions: CreditConfigVersion[];
};

export type CreditReadiness = {
  config_id: string;
  version: number;
  config_sha256: string;
  basis: {
    company: string;
    scope: string;
    standard: string | null;
    currency: string;
  };
  period_end: string;
  amount_unit?: AmountUnit;
  ready_for_full_assessment: boolean;
  has_analysis_run: boolean;
  has_forecast_run: boolean;
  has_existing_debt_schedule: boolean;
  has_proposed_loan: boolean;
  has_pd_inputs: boolean;
  has_lgd_or_collateral: boolean;
  has_bank_economics: boolean;
  missing_inputs: string[];
  provenance_summary: Record<string, number>;
  limitations: string[];
  disclosures: string[];
};

export type CreditRunSummary = {
  id: string;
  config_version_id: string;
  company_id: string;
  engine_version: string;
  currency: string;
  period_end: string;
  aggregate_status: 'complete' | 'provisional' | 'incomplete';
  aggregate_score: Decimal | null;
  illustrative_tier: string | null;
  borrowing_capacity_status: string | null;
  max_affordable_borrowing: Decimal | null;
  total_expected_credit_loss: Decimal | null;
  raroc: Decimal | null;
  break_even_rate: Decimal | null;
  target_raroc_rate: Decimal | null;
  recommendation_status: string | null;
  created_by: string | null;
  created_at: string;
};

export type CreditDimension = {
  dimension: string;
  weight: Decimal;
  status: string;
  score: Decimal | null;
  metrics: Array<{
    metric_code: string;
    value: Decimal | null;
    score: number | null;
    status: string;
    is_proxy: boolean;
    data_quality: string;
    source_note: string;
    observation_ids: string[];
  }>;
  missing_inputs: string[];
  triggered_thresholds: string[];
  explanation: string;
};

export type CreditConstraintLimit = {
  constraint: string;
  scenario: string;
  threshold: Decimal | null;
  raw_limit: Decimal | null;
  limit_amount: Decimal | null;
  status: string;
  reason?: string | null;
  uses_proxy: boolean;
};

export type CreditAssessmentPayload = {
  basis: { company: string; scope: string; standard: string | null; currency: string };
  period_end: string;
  threshold_version: string;
  dimensions: CreditDimension[];
  data_quality: {
    status: string;
    data_quality_warning_count: number;
    provisional_item_count: number;
    missing_metric_count: number;
    standard_unconfirmed: boolean;
    lease_accounting_provisional: boolean;
    issues: string[];
  };
  aggregate_status: string;
  aggregate_score: Decimal | null;
  illustrative_tier: string | null;
  is_calibrated_rating: boolean;
  is_pd_estimate: boolean;
  financial_risk_warning_count: number;
  debt_servicing: Array<{
    scenario_name: string;
    scenario_kind: string;
    end: string;
    existing_principal: Decimal | null;
    existing_interest: Decimal | null;
    lease_obligations: Decimal | null;
    total_existing_debt_service: Decimal | null;
    proposed_new_debt_service: Decimal | null;
    total_debt_service: Decimal | null;
    cfads_amount: Decimal | null;
    cfads_is_proxy: boolean;
    dscr: Decimal | null;
    dscr_status: string;
    notes: string[];
  }>;
  borrowing_capacity: {
    status: string;
    constraints: CreditConstraintLimit[];
    max_affordable_borrowing: Decimal | null;
    binding_constraint: string | null;
    financing_requirement: Decimal | null;
    capacity_vs_requirement_gap: Decimal | null;
    missing_inputs: string[];
    flags: string[];
  } | null;
  readiness: {
    missing_historical_inputs?: string[];
    missing_forecast_inputs?: string[];
    missing_debt_schedule_inputs?: string[];
    missing_lending_assumptions?: string[];
    incompatible_basis_issues?: string[];
    provisional_inputs?: string[];
    unsupported_constraints?: string[];
  };
  disclaimer: string;
};

export type LoanSchedulePayload = {
  terms: {
    principal: Decimal;
    annual_interest_rate: Decimal;
    tenure_months: number;
    frequency: string;
    origination_date: string;
    grace_periods: number;
    structure: string;
    upfront_fee: Decimal;
    annual_commitment_fee: Decimal;
  };
  annual_summary: Array<{
    year_index: number;
    end_date: string;
    opening_principal: Decimal;
    interest: Decimal;
    principal: Decimal;
    fees: Decimal;
    total_debt_service: Decimal;
    closing_principal: Decimal;
  }>;
  rows: Array<{
    period: number;
    payment_date: string;
    in_grace: boolean;
    opening_principal: Decimal;
    interest: Decimal;
    principal: Decimal;
    fees: Decimal;
    total_debt_service: Decimal;
    closing_principal: Decimal;
  }>;
  total_principal: Decimal;
  total_interest: Decimal;
  total_fees: Decimal;
  total_repayment: Decimal;
  peak_debt_service: Decimal;
  average_outstanding_principal: Decimal;
  reconciliation_diff: Decimal;
  flags: string[];
  disclaimer: string;
};

export type AffordabilityPayload = {
  status: string;
  uncovered_loan_years: number[];
  financing_requirement_covered: boolean | null;
  flags: string[];
  years: Array<{
    scenario_name: string;
    end: string;
    existing_debt_service: Decimal | null;
    proposed_debt_service: Decimal | null;
    combined_debt_service: Decimal | null;
    dscr: Decimal | null;
    interest_coverage: Decimal | null;
    debt_to_ebitda: Decimal | null;
    closing_cash: Decimal | null;
    covenant_breaches: string[];
    notes: string[];
  }>;
  disclaimer: string;
};

export type CreditRiskPayload = {
  status: string;
  reason?: string;
  pd_basis?: string;
  lgd_source?: string;
  provenance?: InputProvenance;
  provenance_note?: string | null;
  collateral_recovery?: {
    exposure_at_default: Decimal;
    gross_market_value: Decimal;
    haircut_adjusted_value: Decimal;
    recovery_costs: Decimal;
    net_recovery_before_cap: Decimal;
    capped_recovery: Decimal;
    implied_lgd: Decimal | null;
    flags: string[];
  };
  multi_period_ecl?: {
    pd_basis: string;
    total_undiscounted_el: Decimal;
    total_discounted_el: Decimal;
    final_cumulative_pd: Decimal;
    rows: Array<{
      period: number;
      ead: Decimal;
      input_pd: Decimal;
      survival_start: Decimal;
      marginal_pd: Decimal;
      cumulative_pd: Decimal;
      lgd: Decimal;
      discount_rate: Decimal;
      undiscounted_el: Decimal;
      discounted_el: Decimal;
    }>;
  };
  scenario_weighted_ecl?: {
    weighted_expected_loss: Decimal;
    weighted_cumulative_pd: Decimal;
    scenarios: Array<{
      name: string;
      probability: Decimal;
      expected_loss: Decimal;
      cumulative_pd: Decimal;
    }>;
  };
  disclaimer: string;
};

export type PricingPayload = {
  break_even_rate: Decimal | null;
  break_even_status: string;
  target_raroc_rate: Decimal | null;
  target_raroc_status: string;
  spread_vs_break_even: Decimal | null;
  spread_vs_target_raroc: Decimal | null;
  flags: string[];
  proposed_profitability: {
    profit_basis: string;
    total_exposure_years: Decimal;
    total_interest_income: Decimal;
    total_fee_income: Decimal;
    total_funding_expense: Decimal;
    total_net_interest_income: Decimal;
    total_operating_expense: Decimal;
    total_expected_credit_loss: Decimal;
    total_risk_adjusted_profit: Decimal;
    total_allocated_capital: Decimal | null;
    average_allocated_capital: Decimal | null;
    raroc: Decimal | null;
    raroc_status: string;
    total_economic_profit: Decimal | null;
    npv_profit: Decimal | null;
    net_interest_spread: Decimal | null;
    nim_proxy: Decimal | null;
    el_to_exposure: Decimal | null;
    raroc_surplus_or_shortfall: Decimal | null;
    flags: string[];
  };
  disclaimer: string;
};

export type CreditRecommendationPayload = {
  status: string;
  is_autonomous_approval: boolean;
  supporting_reasons: string[];
  binding_constraints: string[];
  failed_affordability_conditions: string[];
  pricing_shortfalls: string[];
  material_missing_inputs: string[];
  potential_mitigations: string[];
  required_followup: string[];
  disclaimer: string;
};

export type CreditRunDetail = CreditRunSummary & {
  input_sha256: string;
  credit_assessment: CreditAssessmentPayload;
  loan_schedule: LoanSchedulePayload | null;
  affordability: AffordabilityPayload | null;
  credit_risk: CreditRiskPayload | null;
  pricing: PricingPayload | null;
  sensitivity: {
    credit_risk?: {
      driver: string;
      rows: Array<{
        driver: string;
        driver_value: Decimal;
        expected_loss: Decimal;
        delta_vs_base: Decimal;
      }>;
    };
    pricing?: {
      driver: string;
      rows: Array<{
        driver: string;
        driver_value: string;
        total_profit: Decimal;
        raroc: Decimal | null;
        below_target_raroc: boolean | null;
      }>;
    };
  } | null;
  recommendation: CreditRecommendationPayload | null;
  disclosures: string[];
  evidence: {
    config_id?: string;
    config_version?: number;
    config_sha256?: string;
    amount_unit?: AmountUnit | null;
    analysis_run_id?: string | null;
    forecast_run_id?: string | null;
    disclosures: string[];
  };
};

export type CreditJob = {
  id: string;
  job_type: string;
  status: 'pending' | 'running' | 'completed' | 'failed' | 'cancelled';
  progress: number;
  error_message: string | null;
  payload_json: { config_id?: string; request?: { version?: number | null } } | null;
  result_json: { credit_assessment_run_id?: string | null } | null;
};

export type CreditJobAccepted = {
  job_id: string;
  job_type: string;
  status: string;
  config_id: string;
  version: number | null;
  credit_assessment_run_id: string | null;
};

const UNIT_EXPONENT: Record<AmountUnit, number> = {
  units: 0,
  thousands: 3,
  millions: 6,
  crores: 7,
  billions: 9,
};

/** Target institutional display unit: INR -> ₹ crore, other currencies -> {CCY} million. */
export function displayUnitInfo(
  currency: string,
  amountUnit: AmountUnit | null
): { targetExponent: number; prefix: string; suffix: string; locale: string; label: string; powerShift: number } {
  if (amountUnit == null || !Object.hasOwn(UNIT_EXPONENT, amountUnit)) {
    return {
      targetExponent: 0,
      prefix: '',
      suffix: ' (unit unknown)',
      locale: currency.toUpperCase() === 'INR' ? 'en-IN' : 'en-US',
      label: 'Unit unknown',
      powerShift: 0,
    };
  }
  const srcExp = UNIT_EXPONENT[amountUnit];
  if (currency.toUpperCase() === 'INR') {
    return {
      targetExponent: 7,
      prefix: '₹',
      suffix: ' crore',
      locale: 'en-IN',
      label: '₹ crore',
      powerShift: srcExp - 7,
    };
  }
  return {
    targetExponent: 6,
    prefix: `${currency.toUpperCase()} `,
    suffix: ' million',
    locale: 'en-US',
    label: `${currency.toUpperCase()} million`,
    powerShift: srcExp - 6,
  };
}

export function inputUnitLabel(currency: string, amountUnit: AmountUnit | null): string {
  if (amountUnit == null || !Object.hasOwn(UNIT_EXPONENT, amountUnit)) return 'unit unknown';
  const u = amountUnit === 'units' ? 'exact' : amountUnit.replace(/s$/, '');
  return `${currency.toUpperCase()} ${u}`;
}

/** Exact decimal-string scaling by 10^powerShift with ZERO floating-point arithmetic. */
export function scaleDecimalString(raw: string, powerShift: number): string {
  const s = raw.trim();
  const m = /^([+-]?)(\d+)(?:\.(\d*))?(?:[eE]([+-]?\d+))?$/.exec(s);
  if (!m) return s;
  const [, sign, whole, frac = '', expStr = '0'] = m;
  const digits = (whole + frac).replace(/^0+/, '') || '0';
  if (digits === '0') return '0';
  const netExp = Number(expStr) - frac.length + powerShift;
  const totalDigits = digits.length + netExp;
  let out: string;
  if (totalDigits <= 0) {
    out = `0.${'0'.repeat(-totalDigits)}${digits}`;
  } else if (netExp >= 0) {
    out = `${digits}${'0'.repeat(netExp)}`;
  } else {
    out = `${digits.slice(0, totalDigits)}.${digits.slice(totalDigits)}`;
  }
  if (out.includes('.')) out = out.replace(/\.?0+$/, '');
  return `${sign === '-' ? '-' : ''}${out}`;
}

/** Format monetary amount in target institutional unit (₹ crore for INR, {CCY} million otherwise). */
export function formatMoneyScaled(
  raw: string | null | undefined,
  currency: string,
  amountUnit: AmountUnit | null,
  digits = 2
): string {
  if (raw == null || raw.trim() === '') return 'Unavailable';
  const info = displayUnitInfo(currency, amountUnit);
  if (info.suffix === ' (unit unknown)') return `${raw}${info.suffix}`;
  const scaled = scaleDecimalString(raw, info.powerShift);
  const m = /^([+-]?)(\d+)(?:\.(\d*))?$/.exec(scaled);
  if (!m) return scaled;
  const [, sign, whole, frac = ''] = m;
  // Exact BigInt half-up rounding for display only (original string preserved in API/tooltip).
  const padded = frac.padEnd(digits + 1, '0');
  const keep = padded.slice(0, digits);
  const roundDigit = Number(padded[digits] ?? '0');
  let mag = BigInt(whole + keep);
  if (roundDigit >= 5) mag += 1n;
  const factor = 10n ** BigInt(digits);
  const intStr = new Intl.NumberFormat(info.locale).format(mag / factor);
  const decStr = digits > 0 ? `.${String(mag % factor).padStart(digits, '0')}` : '';
  const neg = sign === '-' && mag !== 0n ? '−' : '';
  return `${neg}${info.prefix}${intStr}${decStr}${info.suffix}`;
}

/** Exact unrounded scaled string for title tooltips and verification. */
export function formatMoneyExactTooltip(
  raw: string | null | undefined,
  currency: string,
  amountUnit: AmountUnit | null
): string | undefined {
  if (raw == null || raw.trim() === '') return undefined;
  const info = displayUnitInfo(currency, amountUnit);
  if (info.suffix === ' (unit unknown)') return `${raw}${info.suffix}`;
  return `${info.prefix}${scaleDecimalString(raw, info.powerShift)}${info.suffix} (backend: ${raw} ${inputUnitLabel(currency, amountUnit)})`;
}

/** Exact decimal-string shift: "8.28" (%) -> "0.0828" without float drift. */
export function percentToDecimal(raw: string): string {
  const s = raw.trim();
  if (!s) return '';
  const m = /^([+-]?)(\d+)(?:\.(\d*))?$/.exec(s);
  if (!m) return s;
  const [, sign, whole, frac = ''] = m;
  const digits = whole + frac;
  const decimalPos = whole.length - 2;
  if (decimalPos > 0) {
    const out = digits.slice(0, decimalPos) + '.' + digits.slice(decimalPos);
    return `${sign}${out}`.replace(/\.?0+$/, '') || '0';
  }
  const zeros = '0'.repeat(-decimalPos);
  const out = `0.${zeros}${digits}`.replace(/0+$/, '').replace(/\.$/, '');
  return out === '0' ? '0' : `${sign}${out}`;
}

/** Exact decimal-string shift: "0.0828" -> "8.28" (%) without float drift. */
export function decimalToPercent(raw: string | null | undefined): string {
  if (raw == null || raw.trim() === '') return '';
  const m = /^([+-]?)(\d+)(?:\.(\d*))?$/.exec(raw.trim());
  if (!m) return raw;
  const [, sign, whole, frac = ''] = m;
  const padded = frac.padEnd(2, '0');
  const intPart = (whole + padded.slice(0, 2)).replace(/^0+(?=\d)/, '');
  const rem = padded.slice(2).replace(/0+$/, '');
  return `${sign}${intPart}${rem ? '.' + rem : ''}`;
}

export function formatPercentValue(raw: string | null | undefined, digits = 2): string {
  if (raw == null) return 'Unavailable';
  const num = Number(raw);
  if (!Number.isFinite(num)) return raw;
  return `${(num * 100).toFixed(digits)}%`;
}

export function formatBpsDiff(raw: string | null | undefined): string {
  if (raw == null) return 'Unavailable';
  const num = Number(raw);
  if (!Number.isFinite(num)) return raw;
  const bps = num * 10000;
  return `${bps >= 0 ? '+' : ''}${bps.toFixed(1)} bps`;
}

export function provenanceBadgeLabel(prov?: string | null): string {
  if (prov === 'sourced_contractual') return 'Sourced contractual';
  if (prov === 'hypothetical_assumption') return 'Hypothetical assumption';
  if (prov === 'user_supplied') return 'User supplied';
  return 'Unavailable';
}

export function listCreditConfigs(companyId: string) {
  return request<Page<CreditConfig>>(
    `/credit-assessments/configs?company_id=${encodeURIComponent(companyId)}&limit=100`
  );
}

export function getCreditConfig(configId: string) {
  return request<CreditConfig>(`/credit-assessments/configs/${configId}`);
}

export function createCreditConfig(body: Record<string, unknown>) {
  return request<CreditConfig>('/credit-assessments/configs', {
    method: 'POST',
    body: JSON.stringify(body),
  });
}

export function appendCreditConfigVersion(configId: string, body: Record<string, unknown>) {
  return request<CreditConfigVersion>(`/credit-assessments/configs/${configId}/versions`, {
    method: 'POST',
    body: JSON.stringify(body),
  });
}

export function getCreditReadiness(configId: string, version?: number) {
  const q = version ? `?version=${version}` : '';
  return request<CreditReadiness>(`/credit-assessments/configs/${configId}/readiness${q}`);
}

export function submitCreditRun(configId: string, version?: number, idempotencyKey?: string) {
  return request<CreditJobAccepted>(`/credit-assessments/configs/${configId}/runs`, {
    method: 'POST',
    body: JSON.stringify({
      version: version ?? null,
      idempotency_key: idempotencyKey ?? null,
    }),
  });
}

export function listCreditRuns(companyId: string, configId?: string) {
  const q = new URLSearchParams({ company_id: companyId, limit: '100' });
  if (configId) q.set('config_id', configId);
  return request<Page<CreditRunSummary>>(`/credit-assessments/runs?${q.toString()}`);
}

export function getCreditRun(runId: string) {
  return request<CreditRunDetail>(`/credit-assessments/runs/${runId}`);
}

export function getCreditJob(jobId: string) {
  return request<CreditJob>(`/jobs/${jobId}`);
}

export function cancelCreditJob(jobId: string) {
  return request<CreditJob>(`/jobs/${jobId}/cancel`, { method: 'POST' });
}

export function retryCreditJob(jobId: string) {
  return request<CreditJob>(`/jobs/${jobId}/retry`, { method: 'POST' });
}

export function listForecastRunsForCompany(companyId: string) {
  return request<Page<{ id: string; config_id: string; name: string }>>(
    `/forecasts/configs?company_id=${encodeURIComponent(companyId)}&limit=50`
  ).then(async (page) => {
    const out: Array<{ id: string; label: string; configId: string }> = [];
    for (const cfg of page.items) {
      try {
        const runs = await request<
          Page<{ id: string; config_version_id: string; status: string; created_at: string }>
        >(`/forecasts/runs?config_id=${encodeURIComponent(cfg.id)}&limit=10`);
        for (const r of runs.items) {
          if (r.status === 'completed') {
            out.push({
              id: r.id,
              configId: cfg.id,
              label: `${cfg.name} · ${r.id.slice(0, 8)}`,
            });
          }
        }
      } catch {
        // Ignore unavailable forecast configs when listing optional references.
      }
    }
    return out;
  });
}
