import { all, request } from './api';
import type { Decimal, Job, Page, Query } from './api';

export type RunKind = 'assessment' | 'stress' | 'sensitivity' | 'optimization';
export type RunStatus = 'complete' | 'incomplete' | 'invalid';
export type CandidateFeasibility = 'feasible' | 'infeasible' | 'incomplete' | 'invalid';
export type PortfolioScope = 'total' | 'new';
export type ExposureMeasure = 'committed' | 'outstanding' | 'undrawn' | 'ead';
export type Json = null | boolean | number | string | Json[] | { [key: string]: Json };
export type Snapshot = { [key: string]: Json };

export type MonetaryBasis = { currency: string; scale: string };
export type RiskHorizon = { years: number; pd_basis: 'conditional_hazard' | 'marginal' | 'cumulative' };

export type PortfolioConfigHeader = {
  id: string;
  owner_id: string;
  name: string;
  current_version: number;
  created_at: string;
};

export type PortfolioVersionHeader = {
  id: string;
  config_id: string;
  version: number;
  supersedes_id: string | null;
  config_sha256: string;
  valuation_date: string;
  currency: string;
  amount_unit: string;
  change_reason: string;
  created_by: string | null;
  created_at: string;
};

export type PortfolioVersionDetail = PortfolioVersionHeader & {
  portfolio: Snapshot;
  sources: Snapshot;
};

export type PortfolioConfigDetail = PortfolioConfigHeader & {
  current: PortfolioVersionDetail;
};

export type PortfolioReadinessIssue = {
  code: string;
  severity: 'info' | 'warning' | 'blocker';
  message: string;
  facility_id: string | null;
};

export type PortfolioReadiness = {
  config_id: string;
  version_id: string;
  version: number;
  config_sha256: string;
  valuation_date: string;
  reporting_basis: Record<string, string>;
  facility_count: number;
  borrower_count: number;
  bound_borrower_count: number;
  ready_for_complete_assessment: boolean;
  ready_for_partial_assessment: boolean;
  ready_for_stress_testing: boolean;
  ready_for_optimization: boolean;
  missing_risk_facilities: string[];
  issues: PortfolioReadinessIssue[];
  disclosures: string[];
};

export type PortfolioJobPin = {
  config_id: string;
  config_version_id: string;
  version: number;
  config_sha256: string;
  kind: RunKind;
  engine_version: string;
  input_sha256: string;
  execution: Snapshot;
};

export type PortfolioAccepted = {
  job_id: string;
  job_type: string;
  status: string;
  config_id: string;
  config_version_id: string;
  version: number;
  config_sha256: string;
  kind: RunKind;
  engine_version: string;
  input_sha256: string;
  portfolio_run_id: string | null;
};

export type PortfolioJob = Omit<Job, 'payload_json' | 'result_json'> & {
  created_by: string | null;
  payload_json: PortfolioJobPin | null;
  result_json: { portfolio_run_id?: string | null } | null;
};

export type PortfolioRunHeader = {
  id: string;
  config_id: string;
  config_version_id: string;
  kind: RunKind;
  engine_version: string;
  status: RunStatus;
  input_sha256: string;
  result_sha256: string;
  exposure_at_default: Decimal;
  expected_loss: Decimal;
  has_feasible: boolean | null;
  truncated: boolean | null;
  created_by: string | null;
  created_at: string;
};

export type Exposure = {
  committed: string;
  outstanding: string;
  undrawn: string;
  ead: Decimal;
  known_ead: string;
  missing_ead_committed: string;
};

export type ExposureGroup = {
  category: string | null;
  facility_ids: string[];
  exposure: Exposure;
  share: Decimal;
};

export type Concentration = {
  top_n_borrowers: string[];
  top_n_share: Decimal;
  hhi_0_to_1: Decimal;
  hhi_0_to_10000: Decimal;
  effective_borrower_count: Decimal;
};

export type LossCoverage = {
  expected_loss: Decimal;
  known_loss: Decimal;
  known_exposure: string;
  missing_risk_exposure: string;
  missing_ead_committed: string;
  coverage: Decimal;
  loss_to_ead: Decimal;
  weighted_pd: Decimal;
  weighted_lgd: Decimal;
  pd_covered_ead: string;
  lgd_covered_ead: string;
  uncovered_facility_ids: string[];
};

export type Profitability = {
  compatible: boolean;
  horizon_end: string | null;
  profit_basis: 'pre_tax' | 'after_tax' | null;
  interest: Decimal;
  fees: Decimal;
  funding_cost: Decimal;
  operating_cost: Decimal;
  pricing_expected_loss: Decimal;
  risk_adjusted_profit: Decimal;
  allocated_capital_years: Decimal;
  average_allocated_capital: Decimal;
  economic_capital: Decimal;
  economic_profit: Decimal;
  raroc: Decimal;
  missing_facility_ids: string[];
};

export type Repayment = {
  facility_id: string;
  date: string;
  principal: string;
  interest: string;
};

export type MaturityResult = {
  groups: ExposureGroup[];
  scheduled_repayments: Repayment[];
  principal_by_bucket: Record<string, string>;
  interest_by_bucket: Record<string, string>;
  large_repayments: Repayment[] | null;
  schedule_missing_outstanding: string;
  bullet_outstanding: string;
  bullet_outstanding_by_bucket: Record<string, string>;
  unknown_structure_outstanding: string;
  bullet_share: Decimal;
};

export type PolicyLimit = {
  limit_id: string;
  target: string;
  threshold: string;
  measure: 'amount' | 'share' | 'rate';
  category: string | null;
  money: MonetaryBasis | null;
  severity: 'warning' | 'critical';
  provenance: string;
};

export type PolicyResult = {
  limit: PolicyLimit;
  status: string;
  category: string | null;
  actual: Decimal;
  headroom: Decimal;
  relative_headroom: Decimal;
  affected_exposure: Decimal;
  facility_ids: string[];
  reason: string | null;
};

export type FacilityInput = {
  facility_id: string;
  borrower_id: string;
  group_id?: string | null;
  sector?: string | null;
  geography?: string | null;
  money: MonetaryBasis;
  kind: 'contractual' | 'hypothetical' | 'proposed';
  provenance: string;
  assessment_ref?: string | null;
  advisory_ref?: string | null;
  contract_ref?: string | null;
  committed: string;
  outstanding: string;
  undrawn: string;
  ead?: string | null;
  maturity?: string | null;
  repayment_structure?: string | null;
  annual_rate?: string | null;
  fees?: string | null;
  security?: 'secured' | 'unsecured' | null;
  collateral_ref?: string | null;
  collateral?: Snapshot | null;
  risk?: {
    horizon: RiskHorizon;
    pd: { value: string; source: string; status: string; methodology: string }[];
    lgd: { value: string; source: string; status: string; methodology: string }[];
    future_ead?: string[];
  } | null;
  risk_class?: string | null;
  economic_capital?: string | null;
  economics?: Snapshot | null;
  schedule?: Snapshot | null;
};

export type FacilityResult = {
  facility: FacilityInput;
  exposure: Exposure;
  fx_factor: string;
  horizon: RiskHorizon | null;
  expected_loss: Decimal;
  pd: Decimal;
  lgd: Decimal;
  collateral_recovery: Decimal;
  missing: string[];
  pricing: {
    summary?: Snapshot;
    raroc?: Decimal;
    economic_profit?: Decimal;
    risk_adjusted_profit?: Decimal;
  } | null;
};

export type PortfolioSlice = {
  money: MonetaryBasis;
  kind: string;
  converted: boolean;
  exposure: Exposure;
  facilities: FacilityResult[];
  groups: Record<string, ExposureGroup[]>;
  concentration: Concentration;
  borrower_risk: Record<string, LossCoverage>;
  risk: LossCoverage;
  credit_classes: ExposureGroup[];
  collateral_coverage: Decimal;
  known_collateral_recovery: Decimal;
  collateral_covered_ead: string;
  profitability: Profitability;
  maturity: MaturityResult;
  policies: PolicyResult[];
};

export type PortfolioResult = {
  valuation_date: string;
  concentration_measure: ExposureMeasure;
  risk_horizon: RiskHorizon;
  native: PortfolioSlice[];
  converted: PortfolioSlice[];
  pro_forma: PortfolioSlice | null;
  conversion: Snapshot | null;
  conversion_unavailable: string[];
  maturity_buckets: { label: string; through: string }[];
  empty_policies: PolicyResult[];
  disclaimer: string;
};

export type MetricChange = {
  baseline: Decimal;
  stressed: Decimal;
  absolute: Decimal;
  relative: Decimal;
};

export type PolicyTransition = {
  baseline: PolicyResult;
  stressed: PolicyResult;
  outcome: 'newly_breached' | 'worsened' | 'resolved' | 'incomplete' | 'unchanged';
};

export type CovenantCheck = {
  name?: string;
  metric?: string;
  status: string;
  actual?: Decimal;
  threshold?: Decimal;
  headroom?: Decimal;
  reason?: string | null;
};

export type CovenantTransition = {
  baseline: CovenantCheck;
  stressed: CovenantCheck;
  outcome: 'newly_breached' | 'worsened' | 'resolved' | 'incomplete' | 'unchanged';
};

export type BorrowerYear = {
  end: string;
  revenue?: Decimal;
  ebit?: Decimal;
  ebitda_proxy?: Decimal;
  operating_profit?: Decimal;
  cfads_proxy?: Decimal;
  cash_flow_operations?: Decimal;
  closing_cash?: Decimal;
  cash_shortfall?: Decimal;
  debt_service?: Decimal;
  dscr?: Decimal;
  interest_coverage?: Decimal;
  leverage?: Decimal;
  covenants?: CovenantCheck[];
  [key: string]: unknown;
};

export type BorrowerStress = {
  borrower_id: string;
  source_ref: string | null;
  methodology: 'forecast_backed' | 'direct_credit_only';
  forecast: Snapshot | null;
  years: BorrowerYear[];
  issues: string[];
  resolved_shocks: { scope: string; selector: string | null; shock: { parameter: string; operation: string; change: string } }[];
};

export type LossContribution = {
  category: string | null;
  facility_ids: string[];
  baseline: LossCoverage;
  stressed: LossCoverage;
  complete_loss: MetricChange;
  comparable_known_loss: MetricChange;
};

export type SliceKey = { basis: MonetaryBasis; kind: string; converted: boolean };

export type SliceComparison = {
  key: SliceKey;
  metrics: Record<string, MetricChange>;
  losses: Record<string, LossContribution[]>;
  material_facility_losses: string[];
  policies: PolicyTransition[];
};

export type BorrowerComparison = {
  borrower_id: string;
  end: string;
  metrics: Record<string, MetricChange>;
  covenants: CovenantTransition[];
};

export type StressScenario = {
  name: string;
  kind: string;
  methodology: string;
  portfolio: { parameter: string; operation: string; change: string }[];
  sectors: Record<string, { parameter: string; operation: string; change: string }[]>;
  borrowers: Record<string, { parameter: string; operation: string; change: string }[]>;
};

export type ScenarioResult = {
  scenario: StressScenario;
  status: RunStatus;
  portfolio: PortfolioResult | null;
  facilities: Snapshot[];
  borrowers: BorrowerStress[];
  comparisons: SliceComparison[];
  borrower_comparisons: BorrowerComparison[];
  issues: string[];
};

export type ScenarioRank = {
  key: SliceKey;
  metric: string;
  ranked_best_first: [string, string][];
  worst: string | null;
  unavailable: string[];
};

export type StressComparison = {
  baseline: ScenarioResult;
  scenarios: ScenarioResult[];
  rankings: ScenarioRank[];
};

export type Allocation = {
  opportunity_id: string;
  facility_id: string;
  commitment: string;
  net_funding: Decimal;
  proposed: FacilityInput | null;
  refinanced_facility_id: string | null;
  permission_ref: string | null;
  provenance: string;
};

export type ConstraintCheck = {
  code: string;
  metric: string;
  scope: PortfolioScope;
  scenario: string | null;
  threshold: Decimal;
  actual: Decimal;
  headroom: Decimal;
  relative_headroom: Decimal;
  status: string;
  facility_ids: string[];
  provenance: string;
  reason: string | null;
  indicative_additional_exposure: Decimal;
};

export type OptimizationCandidate = {
  ordinal: number;
  status: CandidateFeasibility;
  allocations: Allocation[];
  deployment: string;
  unallocated_budget: string;
  total: PortfolioSlice | null;
  new: PortfolioSlice | null;
  existing_comparison_basis: MonetaryBasis;
  checks: ConstraintCheck[];
  affordability: Snapshot[];
  total_stresses: ScenarioResult[];
  new_stresses: ScenarioResult[];
  objectives: Record<string, Decimal>;
  capital_usage: Record<string, Decimal>;
  missing: string[];
  binding: string[];
};

export type SelectedAllocation = {
  purpose: string;
  candidate_ordinal: number;
  objective_values: Record<string, Decimal>;
  normalized_score: Decimal;
};

export type Frontier = {
  pricing_end: string | null;
  profit_basis: string | null;
  ordinals: number[];
  selections: SelectedAllocation[];
};

export type SearchCoverage = {
  grid_size: number;
  evaluated: number;
  safely_pruned: number;
  unevaluated: number;
  evaluated_share: string;
  accounted_for_share: string;
  truncated: boolean;
  pruning_reasons: Record<string, number>;
};

export type OptimizationResult = {
  request: Snapshot;
  existing: PortfolioSlice;
  candidates: OptimizationCandidate[];
  search: SearchCoverage;
  status_counts: Record<CandidateFeasibility, number>;
  frontiers: Frontier[];
  objective_directions: Record<string, 'maximize' | 'minimize'>;
  failed_checks: Record<string, number>;
  missing_evidence: Record<string, number>;
  indicative_additional: Record<string, string>;
  disclaimer: string;
};

export type PortfolioRunDetail = PortfolioRunHeader & {
  execution: Snapshot;
  result: Snapshot | null;
  disclosures: string[];
};

export type PortfolioExposureView = {
  run_id: string;
  kind: RunKind;
  scenario: string | null;
  ordinal: number | null;
  scope: PortfolioScope | null;
  data: PortfolioResult | PortfolioSlice | null;
  disclosures: string[];
};

export type PortfolioScenarioList = {
  run_id: string;
  kind: RunKind;
  ordinal: number | null;
  scope: PortfolioScope | null;
  baseline: ScenarioResult | null;
  scenarios: ScenarioResult[];
  rankings: ScenarioRank[];
  disclosures: string[];
};

export type PortfolioSelectedAllocations = {
  run_id: string;
  kind: RunKind;
  status: RunStatus;
  truncated: boolean | null;
  has_feasible: boolean | null;
  frontiers: Frontier[];
  disclosures: string[];
};

export type PortfolioPolicyDiagnostics = {
  run_id: string;
  kind: RunKind;
  status: RunStatus;
  diagnostics: Snapshot;
  disclosures: string[];
};

export type PortfolioEvidenceResponse = {
  config_id: string;
  version_id: string;
  version: number;
  evidence: Snapshot;
  disclosures: string[];
};

export type PortfolioConfigWrite = {
  name?: string;
  request: Snapshot;
  reporting_basis: MonetaryBasis;
  borrowers?: Snapshot;
  change_reason: string;
};

const root = '/portfolios';
const cfgPath = (id: string) => `${root}/configs/${id}`;
const runPath = (cfgId: string, runId: string) => `${cfgPath(cfgId)}/runs/${runId}`;
const post = (body?: unknown): RequestInit => ({
  method: 'POST',
  body: body === undefined ? undefined : JSON.stringify(body),
});

export const portfolioApi = {
  configs: (signal?: AbortSignal) => all<PortfolioConfigHeader>(`${root}/configs`, {}, signal),
  config: (id: string, signal?: AbortSignal) => request<PortfolioConfigDetail>(cfgPath(id), { signal }),
  create: (body: PortfolioConfigWrite) => request<PortfolioConfigDetail>(`${root}/configs`, post(body)),
  versions: (id: string, signal?: AbortSignal) => all<PortfolioVersionHeader>(`${cfgPath(id)}/versions`, {}, signal),
  version: (id: string, version: number, signal?: AbortSignal) =>
    request<PortfolioVersionDetail>(`${cfgPath(id)}/versions/${version}`, { signal }),
  append: (id: string, body: PortfolioConfigWrite) =>
    request<PortfolioVersionDetail>(`${cfgPath(id)}/versions`, post(body)),
  readiness: (id: string, version?: number, signal?: AbortSignal) =>
    request<PortfolioReadiness>(`${cfgPath(id)}/readiness`, { signal }, version ? { version } : {}),
  submit: (id: string, body: { version?: number; execution: Snapshot; idempotency_key?: string }) =>
    request<PortfolioAccepted>(`${cfgPath(id)}/runs`, post(body)),
  runs: (id: string, query: Query = {}, signal?: AbortSignal) =>
    all<PortfolioRunHeader>(`${cfgPath(id)}/runs`, query, signal),
  run: (cfgId: string, runId: string, includeResult = true, signal?: AbortSignal) =>
    request<PortfolioRunDetail>(runPath(cfgId, runId), { signal }, { include_result: String(includeResult) }),
  exposures: (cfgId: string, runId: string, query: Query = {}, signal?: AbortSignal) =>
    request<PortfolioExposureView>(`${runPath(cfgId, runId)}/exposures`, { signal }, query),
  facility: (cfgId: string, runId: string, facilityId: string, query: Query = {}, signal?: AbortSignal) =>
    request<FacilityResult>(`${runPath(cfgId, runId)}/facilities/${encodeURIComponent(facilityId)}`, { signal }, query),
  scenarios: (cfgId: string, runId: string, query: Query = {}, signal?: AbortSignal) =>
    request<PortfolioScenarioList>(`${runPath(cfgId, runId)}/scenarios`, { signal }, query),
  scenario: (cfgId: string, runId: string, name: string, query: Query = {}, signal?: AbortSignal) =>
    request<ScenarioResult>(`${runPath(cfgId, runId)}/scenarios/${encodeURIComponent(name)}`, { signal }, query),
  candidates: (cfgId: string, runId: string, query: Query = {}, signal?: AbortSignal) =>
    request<Page<OptimizationCandidate>>(`${runPath(cfgId, runId)}/candidates`, { signal }, query),
  candidate: (cfgId: string, runId: string, ordinal: number, signal?: AbortSignal) =>
    request<OptimizationCandidate>(`${runPath(cfgId, runId)}/candidates/${ordinal}`, { signal }),
  pareto: (cfgId: string, runId: string, signal?: AbortSignal) =>
    request<PortfolioSelectedAllocations>(`${runPath(cfgId, runId)}/pareto`, { signal }),
  diagnostics: (cfgId: string, runId: string, signal?: AbortSignal) =>
    request<PortfolioPolicyDiagnostics>(`${runPath(cfgId, runId)}/diagnostics`, { signal }),
  evidence: (cfgId: string, query: Query = {}, signal?: AbortSignal) =>
    request<PortfolioEvidenceResponse>(`${cfgPath(cfgId)}/evidence`, { signal }, query),
  jobs: (signal?: AbortSignal) => request<Page<PortfolioJob>>('/jobs', { signal }, { limit: 100 }),
  job: (id: string, signal?: AbortSignal) => request<PortfolioJob>(`/jobs/${id}`, { signal }),
  cancel: (id: string) => request<PortfolioJob>(`/jobs/${id}/cancel`, post()),
  retry: (id: string) => request<PortfolioJob>(`/jobs/${id}/retry`, post()),
};
