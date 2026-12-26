import { useEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { request } from './api';
import type {
  Basis,
  Calculation,
  Evidence,
  Field,
  SourceEvidence,
  TrendSeries,
  YoYTrend,
  Warning,
} from './api';
import {
  fiscalYear,
  formatDecimal,
  formatExactAmount,
  formatRatio,
  human,
  monetaryScale,
  moneyUnit,
} from './format';

export function Status({ status }: { status: string }) {
  const labels: Record<string, string> = {
    COMPUTED: 'Computed',
    PASS: 'Pass',
    FAIL: 'Fail',
    INSUFFICIENT_DATA: 'Insufficient data',
    REVIEW_REQUIRED: 'Review required',
    NOT_APPLICABLE: 'Not applicable',
    provisional: 'Provisional',
    insufficient_data: 'Insufficient data',
    review_required: 'Review required',
    validated: 'Validated',
    unavailable: 'Unavailable',
    matched: 'Reference matched',
    TRIGGERED: 'Triggered',
    CLEAR: 'Clear',
  };
  const tone = ['PASS', 'validated', 'matched', 'CLEAR'].includes(status)
    ? 'positive'
    : status === 'FAIL'
      ? 'negative'
      : ['TRIGGERED', 'REVIEW_REQUIRED', 'review_required'].includes(status)
        ? 'attention'
        : 'neutral';
  return (
    <span
      className={`status ${tone} ${status === 'provisional' ? 'provisional' : ['unavailable', 'insufficient_data', 'INSUFFICIENT_DATA', 'NOT_APPLICABLE'].includes(status) ? 'unavailable' : ''}`}
    >
      <span className="status-dot" />
      {labels[status] ?? human(status)}
    </span>
  );
}

export function Select({
  label,
  value,
  onChange,
  children,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  children: ReactNode;
}) {
  return (
    <label className="select-control">
      <span>{label}</span>
      <select
        aria-label={label}
        value={value}
        onChange={(e) => onChange(e.target.value)}
      >
        {children}
      </select>
    </label>
  );
}

export function SectionTitle({
  title,
  meta,
}: {
  title: string;
  meta?: ReactNode;
}) {
  return (
    <div className="section-title">
      <h2>{title}</h2>
      {meta && <span>{meta}</span>}
    </div>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="empty">{children}</div>;
}

export function YoY({ change }: { change?: YoYTrend['result'] }) {
  if (!change || change.status !== 'COMPUTED') return null;
  const value =
    change.percent_status === 'COMPUTED' && change.percent_change !== null
      ? formatRatio(change.percent_change, 'percent')
      : null;
  if (!value && change.loss_outcome === 'not_applicable') return null;
  const signed =
    value && !value.startsWith('−') && value !== '0.00%' ? `+${value}` : value;
  return (
    <span
      className="yoy"
      title={`${fiscalYear(change.prior_end)} comparison · ${human(change.data_quality)}`}
    >
      <strong>{signed ?? human(change.loss_outcome)}</strong> YoY
      {change.data_quality === 'provisional' && ' · provisional'}
    </span>
  );
}

export function PerformanceChart({
  series,
  basis,
  period,
  onPeriod,
}: {
  series: TrendSeries[];
  basis: Basis;
  period: string;
  onPeriod: (period: string) => void;
}) {
  const measures = [
    {
      code: 'revenue_operations',
      label: 'Revenue from operations',
      tone: 'revenue',
    },
    { code: 'profit_after_tax', label: 'Profit after tax', tone: 'profit' },
  ].map((measure) => ({
    ...measure,
    points:
      series.find((s) => s.result.metric_code === measure.code)?.result
        .points ?? [],
  }));
  const years = [
    ...new Set(measures.flatMap((m) => m.points.map((p) => p.end))),
  ]
    .filter((end) => end <= period)
    .sort()
    .slice(-6);
  if (!years.length)
    return (
      <Empty>No comparable annual history for this reporting basis.</Empty>
    );
  const scale = monetaryScale(basis.currency);
  return (
    <div className="chart">
      <div className="chart-panels">
        {measures.map((measure) => {
          const points = years.map((end) =>
            measure.points.find((p) => p.end === end)
          );
          // Floating point is used only for chart coordinates.
          const coordinates = points.map((p) =>
            p?.value == null ? null : Number(p.value) / 10 ** scale
          );
          const values = coordinates.filter(
            (n): n is number => n !== null && Number.isFinite(n)
          );
          if (!values.length)
            return (
              <div className="chart-panel" key={measure.code}>
                <Empty>
                  No {measure.label.toLowerCase()} history available.
                </Empty>
              </div>
            );
          const maximum = Math.max(0, ...values),
            minimum = Math.min(0, ...values);
          const target = (maximum - minimum || 1) / 3;
          const magnitude = 10 ** Math.floor(Math.log10(target));
          const step =
            ([1, 2, 2.5, 5, 10].find((n) => n * magnitude >= target) ?? 10) *
            magnitude;
          const upper = Math.max(step, Math.ceil(maximum / step) * step);
          const lower = Math.floor(minimum / step) * step;
          const position = (n: number) => (100 * (n - lower)) / (upper - lower);
          const ticks = Array.from(
            { length: Math.round((upper - lower) / step) + 1 },
            (_, i) => lower + i * step
          );
          return (
            <div
              className={`chart-panel ${measure.tone}`}
              key={measure.code}
              role="group"
              aria-label={`${measure.label} history`}
            >
              <div className="plot">
                <div className="axis">
                  {ticks.map((t) => (
                    <span key={t} style={{ bottom: `${position(t)}%` }}>
                      {new Intl.NumberFormat('en-IN', {
                        maximumFractionDigits: 1,
                      }).format(t)}
                    </span>
                  ))}
                </div>
                <div className="plot-body">
                  {ticks.map((t) => (
                    <div
                      key={t}
                      className={`gridline ${t === 0 ? 'zero' : ''}`}
                      style={{ bottom: `${position(t)}%` }}
                    />
                  ))}
                  <div className="bar-groups">
                    {years.map((end, i) => {
                      const point = points[i],
                        value = coordinates[i];
                      const label = `${fiscalYear(end)} · ${measure.label}: ${point?.value == null ? 'Unavailable' : `${formatDecimal(point.value, scale, 1)} ${moneyUnit(basis.currency)} · ${human(point.data_quality)}`}`;
                      return (
                        <button
                          key={end}
                          type="button"
                          className={`bar-group ${end === period ? 'selected' : ''}`}
                          aria-pressed={end === period}
                          aria-label={label}
                          title={label}
                          onClick={() => onPeriod(end)}
                        >
                          {value === null || !Number.isFinite(value) ? (
                            <span
                              className="bar-missing"
                              style={{ bottom: `${position(0)}%` }}
                            >
                              —
                            </span>
                          ) : (
                            <span
                              className="bar"
                              style={{
                                bottom: `${position(Math.min(0, value))}%`,
                                height: `${(Math.abs(value) / (upper - lower)) * 100}%`,
                              }}
                            />
                          )}
                          <span className="year-label">{fiscalYear(end)}</span>
                        </button>
                      );
                    })}
                  </div>
                </div>
              </div>
            </div>
          );
        })}
      </div>
      <p className="chart-note">
        Independent scales · {moneyUnit(basis.currency)} · Select a year to
        update the overview.
      </p>
    </div>
  );
}

export type DetailTarget = {
  label: string;
  field?: Field;
  resultId?: string;
  observationIds: string[];
  warning?: Warning;
};

function SourceMetadata({ evidence }: { evidence: Evidence }) {
  const [feedback, setFeedback] = useState('');
  const identifiers = [
    ['Observation ID', evidence.observation_id],
    ['Document SHA-256', evidence.document_sha256],
    ['Export SHA-256', evidence.export_sha256],
  ];
  return (
    <details className="source-metadata">
      <summary>Technical metadata</summary>
      <dl>
        {identifiers
          .filter(([, value]) => value)
          .map(([label, value]) => (
            <div key={label}>
              <dt>{label}</dt>
              <dd>
                <code>{value}</code>
                <button
                  type="button"
                  className="copy-control"
                  aria-label={`Copy ${label}`}
                  onClick={async () => {
                    try {
                      await navigator.clipboard.writeText(value);
                      setFeedback(`${label} copied`);
                    } catch {
                      setFeedback(
                        'Clipboard unavailable. Select the identifier to copy it.'
                      );
                    }
                  }}
                >
                  Copy
                </button>
              </dd>
            </div>
          ))}
      </dl>
      <span role="status">{feedback}</span>
    </details>
  );
}

export function EvidenceDrawer({
  runId,
  target,
  onClose,
  children,
}: {
  runId: string;
  target: DetailTarget;
  onClose: () => void;
  children?: ReactNode;
}) {
  const [calculation, setCalculation] = useState<Calculation | null>(null);
  const [source, setSource] = useState<SourceEvidence | null>(null);
  const [selected, setSelected] = useState(target.observationIds[0] ?? '');
  const [error, setError] = useState('');
  const closeRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLElement>(null);
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    closeRef.current?.focus();
    const key = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
      if (event.key === 'Tab') {
        const controls = Array.from(
          panelRef.current?.querySelectorAll<HTMLElement>(
            'button:not(:disabled), select, a[href], input, summary'
          ) ?? []
        ).filter((control) => control.getClientRects().length);
        if (!controls?.length) return;
        const first = controls[0],
          last = controls[controls.length - 1];
        if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first.focus();
        }
      }
    };
    window.addEventListener('keydown', key);
    return () => {
      window.removeEventListener('keydown', key);
      previous?.focus();
    };
  }, [onClose]);
  useEffect(() => {
    if (!target.resultId) return;
    const controller = new AbortController();
    request<Calculation>(
      `/analysis-runs/${runId}/calculations/${target.resultId}`,
      { signal: controller.signal }
    )
      .then(setCalculation)
      .catch((e) => {
        if (!controller.signal.aborted) setError(e.message);
      });
    return () => controller.abort();
  }, [runId, target.resultId]);
  useEffect(() => {
    if (!selected) return;
    const controller = new AbortController();
    setSource(null);
    request<SourceEvidence>(
      `/analysis-runs/${runId}/source-evidence`,
      { signal: controller.signal },
      { observation_id: selected }
    )
      .then(setSource)
      .catch((e) => {
        if (!controller.signal.aborted) setError(e.message);
      });
    return () => controller.abort();
  }, [runId, selected]);
  const result = calculation?.result;
  const observationIds = target.observationIds;
  const entries =
    source?.entries ??
    target.field?.evidence
      .filter((e) => e.observation_id === selected)
      .map((evidence) => ({ evidence, key: target.field!.key })) ??
    [];
  const formula =
    result?.formula ?? result?.trigger_formula ?? result?.methodology;
  return (
    <div className="drawer-backdrop" onClick={onClose}>
      <aside
        ref={panelRef}
        className="drawer"
        role="dialog"
        aria-modal="true"
        aria-label={`Evidence for ${target.label}`}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="drawer-header">
          <div>
            <span className="eyebrow">
              {target.field ? 'Source evidence' : 'Calculation and evidence'}
            </span>
            <h2>{target.label}</h2>
          </div>
          <button
            className="icon-button"
            ref={closeRef}
            onClick={onClose}
            aria-label="Close evidence"
          >
            ×
          </button>
        </div>
        {target.field && (
          <div className="drawer-block">
            <div className="evidence-value">
              {formatDecimal(
                target.field.value,
                monetaryScale(target.field.key.basis.currency),
                2
              )}{' '}
              <small>{moneyUnit(target.field.key.basis.currency)}</small>
            </div>
            <Status status={target.field.status} />
            <p>{target.field.reasons.map(human).join(' · ')}</p>
          </div>
        )}
        {target.resultId && (
          <div className="drawer-block">
            <h3>{target.warning ? 'Screening rule' : 'Methodology'}</h3>
            {!result && !error && <p>Loading calculation…</p>}
            {typeof formula === 'string' && (
              <div className="formula">{formula}</div>
            )}
            {result && (
              <dl className="detail-grid">
                {[
                  'value',
                  'observed_value',
                  'threshold_value',
                  'numerator',
                  'denominator',
                  'actual',
                  'expected',
                  'difference',
                  'tolerance',
                  'start_value',
                  'end_value',
                  'years',
                  'source_data_status',
                  'formula_version',
                  'threshold_version',
                  'data_quality',
                ]
                  .filter(
                    (key) =>
                      typeof result[key] === 'string' || result[key] === null
                  )
                  .map((key) => (
                    <div key={key}>
                      <dt>{human(key)}</dt>
                      <dd>
                        {result[key] === null
                          ? '—'
                          : [
                                'actual',
                                'expected',
                                'difference',
                                'tolerance',
                                'numerator',
                                'denominator',
                              ].includes(key)
                            ? formatExactAmount(String(result[key]))
                            : String(result[key])}
                      </dd>
                    </div>
                  ))}
              </dl>
            )}
            {target.warning && <p>{target.warning.explanation}</p>}
            {typeof result?.explanation === 'string' && !target.warning && (
              <p>{result.explanation}</p>
            )}
            {Array.isArray(result?.reasons) && (
              <p>{(result.reasons as string[]).map(human).join(' · ')}</p>
            )}
          </div>
        )}
        {error && (
          <p className="error-message" role="alert">
            {error}
          </p>
        )}
        {children && <div className="drawer-block">{children}</div>}
        {(!children || observationIds.length > 0) && <div className="drawer-block">
          <h3>Source observations</h3>
          {observationIds.length ? (
            <Select
              label="Observation"
              value={selected}
              onChange={(id) => {
                setError('');
                setSelected(id);
              }}
            >
              {observationIds.map((id, index) => (
                <option key={id} value={id}>
                  Observation {index + 1}
                </option>
              ))}
            </Select>
          ) : (
            <p>No source observations available.</p>
          )}
          {selected && entries.length === 0 && !error && (
            <p>Loading source details…</p>
          )}
          {entries.map(({ evidence: e, key }, index) => (
            <div className="source-record" key={`${e.observation_id}-${index}`}>
              <div className="source-name">{e.source.document_name}</div>
              <p>
                {e.source.format.toUpperCase()}{' '}
                {e.source.page
                  ? `· page ${e.source.page}`
                  : [e.source.sheet, e.source.cell].filter(Boolean).join(' · ')}
              </p>
              <dl className="detail-grid">
                <div>
                  <dt>Reported label</dt>
                  <dd>{e.original_label}</dd>
                </div>
                <div>
                  <dt>Reported value</dt>
                  <dd>
                    {formatExactAmount(e.reported_value, key.basis.currency)}
                    {e.reported_value !== null &&
                      ` ${key.basis.currency}${['basic_eps', 'diluted_eps'].includes(key.code) ? '/share' : e.unit && e.unit !== 'units' ? ` ${e.unit}` : ''}`}
                  </dd>
                </div>
                <div>
                  <dt>Original text</dt>
                  <dd>{e.raw_text || '—'}</dd>
                </div>
                <div>
                  <dt>Normalized amount</dt>
                  <dd>
                    {formatExactAmount(e.normalized_value, key.basis.currency)}
                    {e.normalized_value !== null &&
                      ` ${key.basis.currency}${['basic_eps', 'diluted_eps'].includes(key.code) ? '/share' : ''}`}
                  </dd>
                </div>
                <div>
                  <dt>Source check</dt>
                  <dd>{human(e.source_check)}</dd>
                </div>
                <div>
                  <dt>Extraction status</dt>
                  <dd>{human(e.extraction_status)}</dd>
                </div>
                <div>
                  <dt>Origin</dt>
                  <dd>{human(e.origin)}</dd>
                </div>
              </dl>
              {e.issues.length > 0 && (
                <p>Review issues: {e.issues.map(human).join(', ')}</p>
              )}
              {e.correction && (
                <p>
                  Correction: {e.correction.reason} (
                  {human(e.correction.verification_status)})
                </p>
              )}
              <SourceMetadata evidence={e} />
            </div>
          ))}
          {source?.revisions.length ? (
            <p>
              {source.revisions.length} indexed observation revisions are
              retained.
            </p>
          ) : null}
        </div>}
      </aside>
    </div>
  );
}
