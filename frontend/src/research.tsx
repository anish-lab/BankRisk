import { useEffect, useState } from 'react';
import type { ReactNode } from 'react';
import { all } from './api';
import type { Basis, Decimal, Field, Query, Result } from './api';
import { Empty, Status } from './components';
import type { DetailTarget } from './components';
import {
  dateLabel,
  fiscalYear,
  formatDecimal,
  formatRatio,
  human,
  monetaryScale,
  moneyUnit,
} from './format';

export const views = [
  ['overview', 'Overview'],
  ['statements', 'Statements'],
  ['ratios', 'Ratios'],
  ['working-capital', 'Working capital'],
  ['trends', 'Trends'],
  ['validation', 'Validation'],
  ['risk', 'Risk & data quality'],
  ['peers', 'Peers'],
  ['modeling', 'Modeling'],
  ['credit', 'Corporate banking'],
  ['advisory', 'Advisory'],
  ['portfolio', 'Portfolio'],
  ['documents', 'Documents'],
  ['workspace', 'Workspace'],
] as const;
export type View = (typeof views)[number][0];
export function readView(params: URLSearchParams): View {
  return views.find(([id]) => id === params.get('view'))?.[0] ?? 'overview';
}
export type OpenDetail = (target: DetailTarget) => void;
export type ResearchContext = {
  runId: string;
  companyId: string;
  basis: Basis;
  period: string;
  openDetail: OpenDetail;
};

export function basisQuery(context: ResearchContext, period = false): Query {
  return {
    company_id: context.companyId,
    scope: context.basis.scope,
    currency: context.basis.currency,
    standard: context.basis.standard ?? 'UNCONFIRMED',
    period_end: period ? context.period : undefined,
  };
}

export function useRows<T>(path: string, query: Query = {}, refresh = 0) {
  const params = JSON.stringify(query);
  const key = JSON.stringify([path, params, refresh]);
  const [attempt, setAttempt] = useState(0);
  const [result, setResult] = useState<{
    key: string;
    attempt: number;
    rows?: T[];
    error?: string;
  }>();
  useEffect(() => {
    if (!path) return;
    const controller = new AbortController();
    all<T>(path, JSON.parse(params) as Query, controller.signal)
      .then((rows) => {
        if (!controller.signal.aborted) setResult({ key, attempt, rows });
      })
      .catch((error) => {
        if (!controller.signal.aborted)
          setResult({
            key,
            attempt,
            error: error instanceof Error ? error.message : 'Request failed',
          });
      });
    return () => controller.abort();
  }, [path, params, key, attempt]);
  const current =
    result?.key === key && result.attempt === attempt ? result : undefined;
  return {
    rows: current?.rows,
    error: current?.error,
    retry: () => setAttempt((n) => n + 1),
  };
}

export function LoadState<T>({
  load,
  name,
  children,
}: {
  load: ReturnType<typeof useRows<T>>;
  name: string;
  children: (rows: T[]) => ReactNode;
}) {
  if (load.error)
    return (
      <div className="error-banner" role="alert">
        {load.error}
        <button onClick={load.retry}>Retry</button>
      </div>
    );
  if (load.rows === undefined) return <Empty>Loading {name}…</Empty>;
  return children(load.rows);
}

export function ResearchTitle({
  title,
  meta,
  children,
}: {
  title: string;
  meta?: ReactNode;
  children?: ReactNode;
}) {
  return (
    <div className="research-title">
      <div>
        <h2>{title}</h2>
        {meta && <p>{meta}</p>}
      </div>
      {children && <div className="research-controls">{children}</div>}
    </div>
  );
}

export function Segments({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: string;
  options: readonly (readonly [string, string])[];
  onChange: (value: string) => void;
}) {
  return (
    <div className="segments" role="group" aria-label={label}>
      {options.map(([id, text]) => (
        <button
          type="button"
          key={id}
          aria-pressed={id === value}
          onClick={() => onChange(id)}
        >
          {text}
        </button>
      ))}
    </div>
  );
}

const metricNames: Record<string, string> = {
  cash_flow_operations: 'Operating cash flow',
  cash_flow_investing: 'Investing cash flow',
  cash_flow_financing: 'Financing cash flow',
  cash_cash_equivalents: 'Cash and cash equivalents',
  revenue_operations: 'Revenue from operations',
  dso: 'Days sales outstanding',
  dio: 'Days inventory outstanding',
  dpo: 'Days payable outstanding',
  roe_total_equity: 'Return on total equity',
  nwc_to_revenue: 'Working capital to revenue',
  cfo_to_pat: 'Operating cash flow to profit',
  debt_to_equity_excl_leases: 'Debt to equity excluding leases',
  pbt_margin: 'Pre-tax profit margin',
  basic_eps: 'Basic earnings per share',
  diluted_eps: 'Diluted earnings per share',
  capex_to_da: 'Capital expenditure to depreciation',
  fcf_margin: 'Free cash flow margin',
  cfo_to_ebitda_proxy: 'Operating cash flow to EBITDA proxy',
};
export const metricName = (code: string) => metricNames[code] ?? human(code);
export const displayUnit = (unit: string, currency: string) =>
  unit === 'money'
    ? moneyUnit(currency)
    : unit === 'percent'
      ? '%'
      : ['ratio', 'multiple'].includes(unit)
        ? '×'
        : unit === 'pattern'
          ? ''
          : unit;
export function financialValue(value: Decimal, unit: string, currency: string) {
  if (value === null) return '—';
  if (unit === 'money') return formatDecimal(value, monetaryScale(currency), 1);
  if (['ratio', 'multiple', 'percent'].includes(unit))
    return formatRatio(value, unit);
  return `${formatDecimal(value, 0, unit === 'days' ? 1 : 2)}${unit === 'days' ? ' d' : ''}`;
}

export const resultStatus = (item: { status: string; data_quality: string }) =>
  item.status === 'COMPUTED' ? item.data_quality : item.status;

export function fieldDetail(label: string, field: Field): DetailTarget {
  return {
    label,
    field,
    observationIds: [
      ...new Set(
        [
          field.selected_id,
          ...field.evidence.map((e) => e.observation_id),
        ].filter((id): id is string => !!id)
      ),
    ],
  };
}
export function calculationDetail(
  label: string,
  item: Result<{ input_observation_ids: string[] }>
): DetailTarget {
  return {
    label,
    resultId: item.id,
    observationIds: item.result.input_observation_ids,
  };
}

export function ValueLink({
  value,
  status,
  label,
  onClick,
}: {
  value: string;
  status?: string;
  label: string;
  onClick?: () => void;
}) {
  return (
    <span className="value-stack">
      {onClick ? (
        <button
          type="button"
          className="table-value"
          aria-label={label}
          onClick={onClick}
        >
          {value}
        </button>
      ) : (
        <span className="numeric">{value}</span>
      )}
      {status && <Status status={status} />}
    </span>
  );
}

// Only the bar coordinates use floating point. Missing values retain an explicit gap.
export function HistoryPlot({
  points,
  unit,
  currency,
  selected,
  onSelect,
}: {
  points: { end: string; value: Decimal; status: string }[];
  unit: string;
  currency: string;
  selected: string;
  onSelect: (date: string) => void;
}) {
  const values = points
    .flatMap((p) => (p.value === null ? [] : [Number(p.value)]))
    .filter(Number.isFinite);
  if (!values.length)
    return <Empty>No values are available for this series.</Empty>;
  const low = Math.min(0, ...values),
    high = Math.max(0, ...values),
    range = high - low || 1;
  const zero = (-100 * low) / range;
  return (
    <div className="history-chart">
      <div className="history-axis">
        <span>{financialValue(String(high), unit, currency)}</span>
        <span>{financialValue(String(low), unit, currency)}</span>
      </div>
      <div
        className="history-bars"
        style={{ '--zero': `${zero}%` } as React.CSSProperties}
      >
        {points.map(({ end, value, status }) => {
          const n = value === null ? null : Number(value);
          const label = `${dateLabel(end)} · ${financialValue(value, unit, currency)} · ${human(status)}`;
          return (
            <button
              type="button"
              key={end}
              className={end === selected ? 'selected' : ''}
              onClick={() => onSelect(end)}
              aria-pressed={end === selected}
              aria-label={label}
              title={label}
            >
              {n === null || !Number.isFinite(n) ? (
                <span className="history-gap">—</span>
              ) : (
                <span
                  className="history-bar"
                  style={{
                    bottom: `${(100 * (Math.min(n, 0) - low)) / range}%`,
                    height: n === 0 ? '2px' : `${(100 * Math.abs(n)) / range}%`,
                  }}
                />
              )}
              <span className="history-year">{fiscalYear(end)}</span>
            </button>
          );
        })}
      </div>
    </div>
  );
}
