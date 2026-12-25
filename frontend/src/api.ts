const API = (
  import.meta.env.VITE_API_URL ?? 'http://localhost:8000/api/v1'
).replace(/\/$/, '');

export type Decimal = string | null;
export type Query = Record<string, string | number | undefined>;
export type Page<T> = {
  items: T[];
  total: number;
  limit: number;
  offset: number;
};
export type User = {
  id: string;
  email: string;
  role: 'admin' | 'analyst' | 'viewer';
  is_active: boolean;
};
export type Company = {
  id: string;
  legal_name: string;
  ticker: string | null;
  sector: string | null;
  industry: string | null;
  country: string | null;
  reporting_currency: string | null;
  display_name: string | null;
  exchange: string | null;
  isin: string | null;
};
export type Run = {
  id: string;
  status: string;
  created_at: string;
  parameters: { company_ids: string[] | null } | null;
};
export type Basis = {
  company: string;
  scope: 'consolidated' | 'standalone';
  standard: string | null;
  currency: string;
};
export type Evidence = {
  observation_id: string;
  document_sha256: string;
  export_sha256: string;
  document_path: string;
  original_label: string;
  raw_text: string;
  reported_value: Decimal;
  normalized_value: Decimal;
  unit: string | null;
  extraction_status: string;
  source_check: string;
  source: {
    format: string;
    document_name: string;
    page?: number;
    sheet?: string;
    cell?: string;
  };
  issues: string[];
  origin: string;
  correction?: {
    reason: string;
    verification_status: string;
    previous_observation_ids: string[];
  };
};
export type Field = {
  key: {
    basis: Basis;
    statement: string;
    code: string;
    start: string | null;
    end: string;
  };
  status: string;
  value: Decimal;
  selected_id: string | null;
  evidence: Evidence[];
  reasons: string[];
};
export type Statement = {
  basis: Basis;
  statement_type: string;
  start: string | null;
  end: string;
  fields: Field[];
};
export type Result<T> = { id: string; result: T };
export type Ratio = {
  metric_code: string;
  basis: Basis;
  value: Decimal;
  status: string;
  data_quality: string;
  unit: string;
  formula: string;
  formula_version: string;
  input_observation_ids: string[];
  reasons: string[];
  is_proxy: boolean;
};
export type Validation = {
  rule_id: string;
  status: string;
  actual: Decimal;
  expected: Decimal;
  difference: Decimal;
  source_data_status: string;
  target: Field['key'];
  tolerance: Decimal;
  rounding_outcome: string | null;
  reasons: string[];
  input_observation_ids: string[];
};
export type Warning = {
  rule_id: string;
  category: string;
  status: string;
  severity: string | null;
  signal_kind: string;
  explanation: string;
  observed_value: Decimal;
  threshold_value: Decimal;
  data_quality: string;
  input_observation_ids: string[];
  reasons: string[];
};
export type TrendPoint = {
  end: string;
  value: Decimal;
  status: string;
  data_quality: string;
  observation_ids: string[];
};
export type TrendSeries = {
  kind: 'series';
  result: { metric_code: string; points: TrendPoint[] };
};
export type YoYTrend = {
  kind: 'yoy';
  result: {
    metric_code: string;
    current_end: string;
    prior_end: string;
    percent_change: Decimal;
    bps_change: Decimal;
    percent_status: string;
    status: string;
    data_quality: string;
    loss_outcome: string;
  };
};
export type Trend =
  | TrendSeries
  | YoYTrend
  | {
      kind: 'cagr';
      id: string;
      result: {
        metric_code: string;
        start_end: string;
        end_end: string;
        value: Decimal;
        status: string;
        data_quality: string;
        reasons: string[];
        input_observation_ids: string[];
      };
    }
  | { kind: 'profit_vs_cash' | 'consistency'; result: unknown };

export type Metric = Ratio & {
  end: string;
  start: string | null;
  category?: string;
  group?: string;
  pattern_label?: string | null;
};
export type Peer = {
  metric_code: string;
  unit: string;
  scope: Basis['scope'];
  reference_standard: string | null;
  currency: string;
  period_end: string;
  domain: string;
  target_company: string | null;
  eligible_count: number;
  peers_requested: number;
  target_rank: number | null;
  target_percentile: Decimal;
  min_value: Decimal;
  max_value: Decimal;
  q1_value: Decimal;
  median_value: Decimal;
  q3_value: Decimal;
  target_value: Decimal;
  comparison_quality: string;
  explanation: string;
  methodology: string;
  unconfirmed_standard_included: boolean;
  max_period_gap_days: number;
  included_peers: {
    company: string;
    period_end: string;
    value: Decimal;
    data_quality: string;
    observation_ids: string[];
  }[];
  excluded_peers: { company: string; reason: string; detail: string }[];
};
export type ReportDocument = {
  id: string;
  company_id: string;
  filename: string;
  format: 'pdf' | 'xlsx';
  page_count: number | null;
  fiscal_year_label: string | null;
  uploaded_at: string;
  sha256: string;
};
export type JobResult = {
  analysis_run_id: string | null;
  extraction_snapshot_id: string | null;
  document_id: string | null;
};
export type Job = {
  id: string;
  document_id: string | null;
  job_type: string;
  status: string;
  progress: number;
  error_message: string | null;
  created_at: string;
  attempt_count: number;
  attempt_limit: number;
  next_attempt_at: string | null;
  cancel_requested_at: string | null;
  result_json: JobResult | null;
  payload_json: { company_ids?: string[] } | null;
};
export type Calculation = {
  id: string;
  stage: string;
  result: Record<string, unknown>;
};
export type SourceEvidence = {
  observation_id: string;
  entries: {
    key: Field['key'];
    evidence: Evidence;
    field_status: string;
    selected: boolean;
  }[];
  revisions: Record<string, unknown>[];
};

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string
  ) {
    super(message);
  }
}

function csrfToken() {
  const item = document.cookie
    .split('; ')
    .find((value) => value.startsWith('bankrisk_csrf='));
  return item
    ? decodeURIComponent(item.slice('bankrisk_csrf='.length))
    : undefined;
}

export async function request<T>(
  path: string,
  options: RequestInit = {},
  query?: Query
): Promise<T> {
  const url = new URL(API + path);
  for (const [key, value] of Object.entries(query ?? {}))
    if (value !== undefined) url.searchParams.set(key, String(value));
  const headers = new Headers(options.headers);
  if (options.body && typeof options.body === 'string')
    headers.set('Content-Type', 'application/json');
  if (
    options.method &&
    !['GET', 'HEAD', 'OPTIONS'].includes(options.method.toUpperCase())
  ) {
    const token = csrfToken();
    if (token) headers.set('X-CSRF-Token', token);
  }
  const response = await fetch(url, {
    ...options,
    headers,
    credentials: 'include',
  });
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new ApiError(
      response.status,
      body?.error?.message ?? `Request failed (${response.status})`
    );
  }
  return response.status === 204
    ? (undefined as T)
    : (response.json() as Promise<T>);
}

export async function all<T>(
  path: string,
  query: Query = {},
  signal?: AbortSignal
): Promise<T[]> {
  const items: T[] = [];
  for (;;) {
    const page = await request<Page<T>>(
      path,
      { signal },
      { ...query, limit: 100, offset: items.length }
    );
    items.push(...page.items);
    if (items.length >= page.total || page.items.length === 0) return items;
  }
}
