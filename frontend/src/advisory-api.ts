import { all, request } from './api';
import type { Decimal, Job, Query, Page } from './api';

export type Kind = 'deal_structuring' | 'counterfactual_credit' | 'corporate_financing';
export type Group = 'deal' | 'operational' | 'original';
export type Feasibility = 'feasible' | 'infeasible' | 'incomplete' | 'invalid';
export type Json = null | boolean | number | string | Json[] | { [key: string]: Json };
export type Snapshot = { [key: string]: Json };
export type Context = {
  company_id: string; name: string; scope: 'consolidated' | 'standalone'; standard: string | null;
  currency: string; amount_unit: string; period_end: string;
};
export type Config = Context & { id: string; advisory_type: Kind; current_version: number };
export type Version = {
  id: string; version: number; config_sha256: string; config_id: string; change_reason: string;
  analysis_run_id: string | null; forecast_run_id: string | null; credit_run_id: string | null;
};
export type VersionDetail = Version & { advisory_type: Kind; inputs: Snapshot; source_snapshots: Snapshot };
export type ConfigDetail = Config & { current: VersionDetail };
export type Sources = Pick<Version, 'analysis_run_id' | 'forecast_run_id' | 'credit_run_id'>;
export type VersionWrite = {
  configuration: { advisory_type: Kind; inputs: Snapshot }; change_reason: string; sources?: Partial<Sources>;
};
export type Readiness = {
  eligible_for_execution: boolean; material_inputs_complete: boolean;
  issues: { code: string; message: string; scenario: string | null; period_end: string | null }[];
};
export type Counts = Record<Feasibility, number>;
export type Run = {
  id: string; config_id: string; config_version_id: string; company_id: string; version: number;
  config_sha256: string; advisory_type: Kind; engine_version: string; currency: string; amount_unit: string;
  period_end: string; created_at: string; counts: Counts; evaluated: number; total_search_space: string;
  truncated: boolean; result_sha256: string; input_sha256: string; maximum_feasible_net_funding: Decimal;
};
export type RunDetail = Run & { scope: Context['scope']; standard: string | null; sources: Snapshot; disclosures: string[] };
export type Pin = {
  config_id: string; config_version_id: string; version: number; advisory_type: Kind; config_sha256: string;
};
export type Receipt = Pin & { job_id: string; status: string; advisory_run_id: string | null };
export type AdvisoryJob = Omit<Job, 'payload_json' | 'result_json'> & {
  created_by: string | null;
  payload_json: Pin | null; result_json: { advisory_run_id: string | null } | null;
};
export type Candidate = {
  ordinal: number; group: Group; status: Feasibility; net_funding: Decimal; borrower_or_debt_cost: Decimal;
  bank_raroc: Decimal; bank_economic_profit: Decimal; expected_credit_loss: Decimal; dilution: Decimal;
  allocation: Record<string, Decimal> | null;
};
export type Check = { name: string; actual: Decimal; limit: Decimal; relation: 'minimum' | 'maximum';
  headroom: Decimal; status: string; context: string | null };
export type Terms = {
  principal: string; annual_interest_rate: string; tenure_months: number; frequency: string;
  structure: string; grace_periods: number; upfront_fee: string; annual_commitment_fee: string;
};
export type Affordability = {
  years: { scenario_name: string; end: string; dscr: Decimal; interest_coverage: Decimal;
    post_loan_debt_to_ebitda_proxy: Decimal; cash_after_proposed_service: Decimal }[];
};
export type DealResult = {
  terms: Terms | null; checks: Check[]; affordability: Affordability[]; missing: string[]; invalid_reason: string | null;
  funding_status: string | null; schedule: { total_interest: Decimal; total_fees: Decimal; peak_debt_service: Decimal } | null;
};
export type Counterfactual = {
  candidate: DealResult; changes: { lever: string; original: string | null; revised: string | null }[];
  resolved: string[]; remaining_failed: string[]; newly_failed: string[];
  remaining_unavailable: string[]; newly_unavailable: string[];
  combined_net_funding: Decimal; original_funding_requirement: Decimal; operational_case: Snapshot | null;
};
export type Issue = { gross_proceeds: Decimal; issuance_cost: Decimal; net_proceeds: Decimal;
  schedule?: { terms: Terms }; effective_annual_yield?: Decimal; required_return?: Decimal;
  indicative_annual_equity_charge?: Decimal; post_money?: Decimal; new_shares?: Decimal };
export type FinanceResult = {
  loan: Issue | null; bond: Issue | null; equity: Issue | null;
  gross_raised: Decimal; net_usable_proceeds: Decimal; funding_coverage: Decimal;
  total_contractual_financing_outflows: Decimal; debt_financing_cost: Decimal;
  effective_annual_borrowing_cost: Decimal; residual_debt_at_comparison_end: Decimal;
  pv_debt_outflows_including_residual: Decimal; maturity_concentration: Decimal; dilution: Decimal;
  wacc: { wacc: Decimal } | null; checks: Check[]; missing: string[]; invalid_reason: string | null;
  years: { scenario: string; end: string; principal_paid: Decimal; interest_paid: Decimal; annual_refinancing_gap: Decimal;
    balance_sheet: Record<string, Decimal>; reconciliations: Record<string, Decimal> }[];
};
export type CandidateDetail = { summary: Candidate } & (
  { advisory_type: 'deal_structuring'; result: DealResult }
  | { advisory_type: 'counterfactual_credit'; result: DealResult | Counterfactual }
  | { advisory_type: 'corporate_financing'; result: FinanceResult }
);
export type Frontier = { method: 'pareto' | 'weighted_ranking' | 'nondominated_changes'; candidate_ordinals: number[];
  objective_directions: Record<string, 'minimize' | 'maximize'> };
export type Alternative = { purpose: string; candidate_ordinal: number; group: Group;
  binding_constraints: string[]; objective_gaps: Record<string, Decimal>; change_cost: Decimal };
export type Diagnostics = {
  evaluated: number; evaluation_limit: number; coverage: Decimal; truncated: boolean;
  rejection_counts: Record<string, number>; missing_counts: Record<string, number>;
  constraint_diagnostics: { check: Check; scenario: string | null; period_end: string | null;
    absolute_shortfall: Decimal; relative_shortfall: Decimal; unavailable_reason: string | null }[];
  isolated_requirements: { constraint: string; context: string | null; action: string; amount: Decimal; unit: string; methodology: string }[];
  information_requests: { code: string; evidence_requested: string; why_it_matters: string; blocks: string[]; blocked_checks: number }[];
};

const root = '/advisory';
const configPath = (id: string) => `${root}/configs/${id}`;
const runPath = (id: string) => `${root}/runs/${id}`;
const post = (body?: unknown): RequestInit => ({ method: 'POST', body: body === undefined ? undefined : JSON.stringify(body) });

export const advisoryApi = {
  configs: (company: string, kind: Kind, signal?: AbortSignal) =>
    all<Config>(`${root}/configs`, { company_id: company, advisory_type: kind }, signal),
  versions: (id: string, signal?: AbortSignal) => all<Version>(`${configPath(id)}/versions`, {}, signal),
  version: (id: string, version: number, signal?: AbortSignal) =>
    request<VersionDetail>(`${configPath(id)}/versions/${version}`, { signal }),
  readiness: (id: string, version: number, signal?: AbortSignal) =>
    request<Readiness>(`${configPath(id)}/readiness`, { signal }, { version }),
  create: (body: Context & VersionWrite) => request<ConfigDetail>(`${root}/configs`, post(body)),
  append: (id: string, body: VersionWrite) => request<VersionDetail>(`${configPath(id)}/versions`, post(body)),
  submit: (id: string, version: number, key: string) =>
    request<Receipt>(`${configPath(id)}/runs`, post({ version, idempotency_key: key })),
  runs: (company: string, kind: Kind, signal?: AbortSignal) =>
    all<Run>(`${root}/runs`, { company_id: company, advisory_type: kind }, signal),
  run: (id: string, signal?: AbortSignal) => request<RunDetail>(runPath(id), { signal }),
  diagnostics: (id: string, signal?: AbortSignal) => request<Diagnostics>(`${runPath(id)}/diagnostics`, { signal }),
  frontier: (id: string, signal?: AbortSignal) => request<Frontier>(`${runPath(id)}/frontier`, { signal }),
  alternatives: (id: string, signal?: AbortSignal) => request<Page<Alternative>>(`${runPath(id)}/alternatives`, { signal }, { limit: 12 }),
  candidates: (id: string, query: Query, signal?: AbortSignal) => request<Page<Candidate>>(`${runPath(id)}/candidates`, { signal }, query),
  plot: (id: string, signal?: AbortSignal) => all<Candidate>(`${runPath(id)}/candidates`, {}, signal),
  candidate: (id: string, ordinal: number, group: Group, signal?: AbortSignal) =>
    request<CandidateDetail>(`${runPath(id)}/candidates/${ordinal}`, { signal }, { group }),
  evidence: (id: string, signal?: AbortSignal) => request<VersionDetail>(`${runPath(id)}/evidence`, { signal }),
  jobs: (signal?: AbortSignal) => request<Page<AdvisoryJob>>('/jobs', { signal }, { limit: 100 }),
  job: (id: string, signal?: AbortSignal) => request<AdvisoryJob>(`/jobs/${id}`, { signal }),
  cancel: (id: string) => request<AdvisoryJob>(`/jobs/${id}/cancel`, post()),
  retry: (id: string) => request<AdvisoryJob>(`/jobs/${id}/retry`, post()),
};
