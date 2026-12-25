import { request } from './api';
import type { Decimal, Page } from './api';

export type ForecastConfig = {
  id: string;
  company_id: string;
  name: string;
  scope: 'consolidated' | 'standalone';
  standard: string | null;
  currency: string;
  opening_end: string;
  horizon_years: number;
  methodology_version: string;
  current_version: number;
  created_by: string | null;
  created_at: string;
};

export type ProvenanceInput = {
  value: Decimal;
  source: 'observed' | 'historical_suggestion' | 'manual';
  methodology: string;
  status: 'validated' | 'provisional' | 'user_supplied';
  evidence?: Array<{
    observation_id?: string;
    document_sha256?: string;
    original_label?: string;
    reported_value?: Decimal;
    normalized_value?: Decimal;
    unit?: string;
    source_check?: string;
    source?: { format?: string; document_name?: string; page?: number };
  }>;
};

export type ForecastConfigVersion = {
  id: string;
  config_id: string;
  version: number;
  supersedes_id: string | null;
  config_sha256: string;
  analysis_run_id: string | null;
  use_suggestions: boolean;
  monetary_quantum: Decimal;
  opening_overrides: Record<string, ProvenanceInput>;
  annual_assumptions: Array<Record<string, ProvenanceInput>>;
  scenarios: Array<{
    name: string;
    kind: 'base' | 'optimistic' | 'pessimistic' | 'custom';
    annual: Array<Record<string, ProvenanceInput>>;
    use_suggestions: boolean;
    illustration?: string | null;
  }>;
  minimum_cash: string[] | null;
  change_reason: string;
  created_at: string;
};

export type ForecastReadiness = {
  config_id: string;
  version: number;
  complete: boolean;
  historical_opening_keys: string[];
  historical_suggestion_keys: string[];
  requirements: Array<{
    kind: string;
    name: string;
    end: string;
    reason: string;
    blocks: Array<{ end: string; path: string }>;
  }>;
  failed_reconciliations: Array<{ end: string; path: string }>;
  disclosures: string[];
};

export type ForecastYearData = {
  end: string;
  assumptions: Record<string, ProvenanceInput>;
  income_statement: Record<string, Decimal>;
  balance_sheet: Record<string, Decimal>;
  cash_flow: Record<string, Decimal>;
  schedules: Record<string, Record<string, Decimal>>;
  reconciliation: Record<string, Decimal>;
  funding_shortfall: Decimal;
  status: 'complete' | 'incomplete' | 'unbalanced';
  diagnostics: string[];
};

export type ForecastModel = {
  basis: {
    company: string;
    scope: string;
    standard: string | null;
    currency: string;
  };
  opening_end: string;
  opening: Record<string, ProvenanceInput>;
  years: ForecastYearData[];
  methodology: string;
  monetary_quantum: Decimal;
};

export type ScenarioSummary = {
  id: string;
  scenario_name: string;
  scenario_kind: 'base' | 'optimistic' | 'pessimistic' | 'custom';
  complete: boolean;
  has_unbalanced: boolean;
  peak_funding_requirement: Decimal;
  first_shortfall_date: string | null;
  shortfall_timing: string;
  borrowing_treatment: string;
  comparison: Array<{ end: string; values: Record<string, Decimal> }>;
  illustration?: string | null;
};

export type ForecastRunSummary = {
  id: string;
  config_version_id: string;
  input_sha256: string;
  engine_version: string;
  status: string;
  complete: boolean;
  has_unbalanced: boolean;
  created_at: string;
  scenarios: ScenarioSummary[];
  disclosures: string[];
};

export type FundingData = {
  years: Array<{
    end: string;
    minimum_cash: Decimal;
    closing_cash_before_additional_funding: Decimal;
    surplus_or_shortfall: Decimal;
    annual_gap: Decimal;
    incremental_funding: Decimal;
    cumulative_funding: Decimal;
    scheduled_net_borrowing: Decimal;
    cfads_proxy: Decimal;
    forecast_status: string;
  }>;
  peak_requirement: Decimal;
  first_shortfall: string | null;
  shortfall_timing: string;
  borrowing_treatment: string;
};

export type ForecastSensitivityData = {
  axes: Array<{
    assumption: string;
    start: Decimal;
    stop: Decimal;
    step: Decimal;
    year: number | null;
  }>;
  coordinates: string[][];
  outcome: string;
  year: number | null;
  base_value: Decimal;
  cells: Array<{
    coordinates: string[];
    value: Decimal;
    absolute_change: Decimal;
    percentage_change: Decimal;
    status: 'available' | 'unavailable' | 'invalid';
    reason: string | null;
    percentage_unavailable_reason: string | null;
    forecast_status: string | null;
  }>;
};

export type ValuationRun = {
  id: string;
  company_id: string;
  forecast_run_id: string | null;
  scenario_result_id: string | null;
  input_sha256: string;
  methodology_version: string;
  valuation_nature: string;
  valuation_date: string | null;
  currency: string;
  status: string;
  wacc: Decimal;
  enterprise_value: Decimal;
  equity_value: Decimal;
  implied_value_per_share: Decimal;
  assumptions: Record<string, unknown>;
  dcf: {
    discounting_convention: string;
    wacc: Decimal;
    pv_projected_fcff: Decimal;
    enterprise_value: Decimal;
    terminal_value_share_of_ev: Decimal;
    projected_years: Array<{
      period: number;
      end: string;
      ebit: Decimal;
      nopat: Decimal;
      depreciation: Decimal;
      capex: Decimal;
      nwc_change: Decimal;
      fcff: Decimal;
      discount_factor: Decimal;
      present_value: Decimal;
      flags: string[];
    }>;
    terminal: {
      method: string;
      terminal_metric_name: string;
      terminal_metric_value: Decimal;
      terminal_value: Decimal;
      present_value: Decimal;
      implied_perpetual_growth: Decimal;
      flags: string[];
    };
    equity_bridge: {
      enterprise_value: Decimal;
      total_debt: Decimal;
      excess_cash: Decimal;
      operating_cash_excluded: Decimal;
      non_operating_assets: Decimal;
      minority_interest: Decimal;
      preferred_equity: Decimal;
      other_adjustments: Decimal;
      equity_value: Decimal;
      diluted_shares: Decimal;
      implied_value_per_share: Decimal;
      cash_reconciliation_difference: Decimal;
      missing_inputs: string[];
      flags: string[];
    };
    missing_inputs: string[];
    flags: string[];
    disclaimer: string;
  } | null;
  comparables: Array<{
    multiple: string;
    is_proxy: boolean;
    eligible_peers: string[];
    peer_multiples: Record<string, Decimal>;
    excluded_peers: Array<{ company: string; reason: string; detail: string }>;
    eligible_count: number;
    min_multiple: Decimal;
    q1_multiple: Decimal;
    median_multiple: Decimal;
    q3_multiple: Decimal;
    max_multiple: Decimal;
    implied_metric: string;
    implied_range: Record<string, Decimal>;
    implied_equity_range: Record<string, Decimal>;
    implied_per_share_range: Record<string, Decimal>;
    flags: string[];
  }> | null;
  sensitivity: {
    wacc_values: string[];
    terminal_growth_values: string[];
    base_enterprise_value: Decimal;
    cells: Array<{
      wacc: string;
      terminal_growth: string;
      enterprise_value: Decimal;
      equity_value: Decimal;
      terminal_value_share_of_ev: Decimal;
      ev_delta_vs_base: Decimal;
      status: 'available' | 'unavailable' | 'invalid';
      reason: string | null;
      flags: string[];
    }>;
  } | null;
  readiness: {
    forecast_complete: boolean;
    missing_forecast_inputs: string[];
    missing_wacc_inputs: string[];
    missing_terminal_inputs: string[];
    missing_equity_bridge_inputs: string[];
    missing_market_inputs: string[];
    methodologies: Record<string, 'supported' | 'provisional' | 'blocked'>;
    provenance_counts: Record<string, number>;
    notes: string[];
  };
  created_at: string;
  disclosures: string[];
};

export type JobAccepted = {
  job_id: string;
  job_type: string;
  status: string;
  idempotency_key: string | null;
};

export type JobStatusInfo = {
  id: string;
  job_type: string;
  status: 'pending' | 'running' | 'completed' | 'failed' | 'cancelled';
  progress: number;
  error_message: string | null;
  result_json: {
    forecast_run_id?: string | null;
    valuation_run_id?: string | null;
  } | null;
};

export const listForecastConfigs = (companyId?: string) =>
  request<Page<ForecastConfig>>(
    '/forecasts/configs',
    {},
    { company_id: companyId, limit: 50 }
  );

export const createForecastConfig = (body: Record<string, unknown>) =>
  request<ForecastConfig>('/forecasts/configs', {
    method: 'POST',
    body: JSON.stringify(body),
  });

export const getConfigVersions = (configId: string) =>
  request<ForecastConfigVersion[]>(`/forecasts/configs/${configId}/versions`);

export const appendConfigVersion = (
  configId: string,
  body: Record<string, unknown>
) =>
  request<ForecastConfigVersion>(`/forecasts/configs/${configId}/versions`, {
    method: 'POST',
    body: JSON.stringify(body),
  });

export const getConfigReadiness = (configId: string, version?: number) =>
  request<ForecastReadiness>(
    `/forecasts/configs/${configId}/readiness`,
    {},
    { version }
  );

export const submitForecastRun = (
  configId: string,
  body: Record<string, unknown>
) =>
  request<JobAccepted>(`/forecasts/configs/${configId}/runs`, {
    method: 'POST',
    body: JSON.stringify(body),
  });

export const listForecastRuns = (configId?: string) =>
  request<Page<ForecastRunSummary>>(
    '/forecasts/runs',
    {},
    { config_id: configId, limit: 50 }
  );

export const getRunStatements = (runId: string, scenario?: string) =>
  request<{
    forecast_run_id: string;
    scenario_name: string;
    scenario_kind: string;
    complete: boolean;
    forecast: ForecastModel;
    disclosures: string[];
  }>(`/forecasts/runs/${runId}/statements`, {}, { scenario });

export const getRunFunding = (runId: string, scenario?: string) =>
  request<{
    forecast_run_id: string;
    scenario_name: string;
    funding: FundingData;
    disclosures: string[];
  }>(`/forecasts/runs/${runId}/funding`, {}, { scenario });

export const getRunSensitivity = (runId: string, scenario?: string) =>
  request<{
    forecast_run_id: string;
    scenario_name: string;
    sensitivity: ForecastSensitivityData | null;
  }>(`/forecasts/runs/${runId}/sensitivity`, {}, { scenario });

export const getRunReconciliation = (runId: string, scenario?: string) =>
  request<{
    forecast_run_id: string;
    scenario_name: string;
    readiness: {
      complete: boolean;
      requirements: ForecastReadiness['requirements'];
      failed_reconciliations: Array<{ end: string; path: string }>;
    };
    reconciliations: Array<{
      end: string;
      status: string;
      checks: Record<string, Decimal>;
    }>;
    disclosures: string[];
  }>(`/forecasts/runs/${runId}/reconciliation`, {}, { scenario });

export const getRunValuationReadiness = (runId: string, scenario?: string) =>
  request<{
    forecast_run_id: string;
    scenario_name: string;
    readiness: ValuationRun['readiness'];
    disclosures: string[];
  }>(`/forecasts/runs/${runId}/valuation-readiness`, {}, { scenario });

export const submitValuationRun = (body: Record<string, unknown>) =>
  request<JobAccepted>('/valuations/runs', {
    method: 'POST',
    body: JSON.stringify(body),
  });

export const listValuationRuns = (companyId?: string, forecastRunId?: string) =>
  request<Page<ValuationRun>>(
    '/valuations/runs',
    {},
    { company_id: companyId, forecast_run_id: forecastRunId, limit: 50 }
  );

export const getJobStatus = (jobId: string) =>
  request<JobStatusInfo>(`/jobs/${jobId}`);

export const cancelJob = (jobId: string) =>
  request<JobStatusInfo>(`/jobs/${jobId}/cancel`, { method: 'POST' });

export const retryJob = (jobId: string) =>
  request<JobStatusInfo>(`/jobs/${jobId}/retry`, { method: 'POST' });

/** Pure display helpers (zero financial formula computation in JS). */
export function modelingHeatTone(
  val: number | null,
  min: number,
  max: number
): string {
  if (val === null || !Number.isFinite(val)) return 'heat-na';
  const span = max - min;
  if (span <= 0) return 'heat-mid';
  const ratio = (val - min) / span;
  if (ratio >= 0.72) return 'heat-high';
  if (ratio >= 0.38) return 'heat-mid';
  return 'heat-low';
}

export function provenanceTag(source?: string, status?: string): string {
  if (!source) return 'Unavailable';
  if (source === 'observed')
    return status === 'validated' ? 'Observed · validated' : 'Observed · provisional';
  if (source === 'historical_suggestion') return 'Historical suggestion';
  return 'Manual / illustrative';
}
