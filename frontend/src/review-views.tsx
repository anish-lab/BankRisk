import { useState } from 'react';
import type { Peer, Result, Validation, Warning } from './api';
import { Empty, SectionTitle, Select, Status } from './components';
import {
  basisLabel,
  dateLabel,
  formatDecimal,
  formatExactAmount,
  human,
} from './format';
import {
  basisQuery,
  calculationDetail,
  displayUnit,
  financialValue,
  LoadState,
  metricName,
  ResearchTitle,
  Segments,
  useRows,
} from './research';
import type { ResearchContext } from './research';
import { comparablePeer } from './selection';

const validationStates = [
  ['all', 'All checks'],
  ['FAIL', 'Failed'],
  ['REVIEW_REQUIRED', 'Review required'],
  ['INSUFFICIENT_DATA', 'Insufficient data'],
  ['PASS', 'Passed'],
] as const;

export function ValidationView({ context }: { context: ResearchContext }) {
  const load = useRows<Result<Validation>>(
    `/analysis-runs/${context.runId}/validations`,
    basisQuery(context, true)
  );
  const [status, setStatus] = useState('all');
  const amount = (value: Validation['actual']) =>
    value === null ? '—' : formatExactAmount(value, context.basis.currency);
  return (
    <section className="research-view">
      <ResearchTitle
        title="Accounting validation"
        meta={`${basisLabel(context.basis)} · ${dateLabel(context.period)} · normalized amounts`}
      />
      <LoadState load={load} name="validation checks">
        {(rows) => {
          const order = [
            'FAIL',
            'REVIEW_REQUIRED',
            'INSUFFICIENT_DATA',
            'PASS',
          ];
          const filtered = rows
            .filter(
              ({ result }) => status === 'all' || result.status === status
            )
            .sort(
              (a, b) =>
                order.indexOf(a.result.status) - order.indexOf(b.result.status)
            );
          const options = validationStates.map(
            ([id, label]) =>
              [
                id,
                `${label} (${id === 'all' ? rows.length : rows.filter((r) => r.result.status === id).length})`,
              ] as const
          );
          return (
            <>
              <Segments
                label="Reconciliation outcome"
                value={status}
                options={options}
                onChange={setStatus}
              />
              {!filtered.length ? (
                <Empty>No reconciliation checks match this selection.</Empty>
              ) : (
                <div className="table-wrap">
                  <table className="check-table">
                    <thead>
                      <tr>
                        <th scope="col">Check</th>
                        <th scope="col">Outcome & source</th>
                        <th scope="col" className="numeric">
                          Actual
                        </th>
                        <th scope="col" className="numeric">
                          Expected
                        </th>
                        <th scope="col" className="numeric">
                          Difference
                        </th>
                        <th scope="col" className="numeric">
                          Tolerance
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      {filtered.map((item) => {
                        const r = item.result;
                        return (
                          <tr key={item.id}>
                            <th scope="row">
                              <button
                                className="ratio-link"
                                onClick={() =>
                                  context.openDetail(
                                    calculationDetail(
                                      `${r.rule_id} · ${metricName(r.target.code)}`,
                                      item
                                    )
                                  )
                                }
                              >
                                {r.rule_id} · {metricName(r.target.code)}
                              </button>
                              {r.reasons.length > 0 && (
                                <small>{human(r.reasons[0])}</small>
                              )}
                            </th>
                            <td>
                              <Status status={r.status} />
                              <small>{human(r.source_data_status)}</small>
                            </td>
                            <td className="numeric">{amount(r.actual)}</td>
                            <td className="numeric">{amount(r.expected)}</td>
                            <td className="numeric">{amount(r.difference)}</td>
                            <td className="numeric">{amount(r.tolerance)}</td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </>
          );
        }}
      </LoadState>
    </section>
  );
}

export function RiskView({ context }: { context: ResearchContext }) {
  const [mode, setMode] = useState('financial-risk-warnings');
  const [status, setStatus] = useState('priority');
  const [severity, setSeverity] = useState('all');
  const load = useRows<Result<Warning>>(
    `/analysis-runs/${context.runId}/${mode}`,
    basisQuery(context, true)
  );
  const severityOrder = ['critical', 'high', 'moderate', 'low', ''];
  return (
    <section className="research-view">
      <ResearchTitle
        title="Risk & data quality"
        meta={`${basisLabel(context.basis)} · ${dateLabel(context.period)}`}
      >
        <Select label="Finding status" value={status} onChange={setStatus}>
          <option value="priority">Needs attention</option>
          <option value="all">All statuses</option>
          {['TRIGGERED', 'REVIEW_REQUIRED', 'INSUFFICIENT_DATA', 'CLEAR'].map(
            (s) => (
              <option key={s} value={s}>
                {human(s.toLowerCase())}
              </option>
            )
          )}
        </Select>
        <Select label="Severity" value={severity} onChange={setSeverity}>
          <option value="all">All severities</option>
          {severityOrder.slice(0, -1).map((s) => (
            <option key={s} value={s}>
              {human(s)}
            </option>
          ))}
        </Select>
      </ResearchTitle>
      <Segments
        label="Warning category"
        value={mode}
        options={[
          ['financial-risk-warnings', 'Financial risk'],
          ['data-quality-warnings', 'Data quality'],
        ]}
        onChange={(value) => {
          setMode(value);
          setStatus('priority');
          setSeverity('all');
        }}
      />
      <LoadState load={load} name="screening results">
        {(rows) => {
          const shown = rows.filter(
            ({ result: r }) =>
              (status === 'all' ||
                (status === 'priority'
                  ? [
                      'TRIGGERED',
                      'REVIEW_REQUIRED',
                      'INSUFFICIENT_DATA',
                    ].includes(r.status)
                  : r.status === status)) &&
              (severity === 'all' || r.severity === severity)
          );
          shown.sort(
            (a, b) =>
              severityOrder.indexOf(a.result.severity ?? '') -
              severityOrder.indexOf(b.result.severity ?? '')
          );
          return (
            <>
              <p className="footnote research-note">
                {rows.filter((r) => r.result.status === 'TRIGGERED').length}{' '}
                triggered across {rows.length} screening results.{' '}
                {mode === 'data-quality-warnings'
                  ? 'Screening results do not establish data completeness.'
                  : 'Screening signals support review and require analyst interpretation.'}
              </p>
              {!shown.length ? (
                <Empty>No findings match this filter.</Empty>
              ) : (
                <ul className="finding-list">
                  {shown.map((item) => {
                    const w = item.result;
                    return (
                      <li key={item.id}>
                        <div className="finding-marker">
                          <Status status={w.status} />
                          {w.severity && (
                            <span className={`severity ${w.severity}`}>
                              {human(w.severity)}
                            </span>
                          )}
                        </div>
                        <div>
                          <h3>
                            {human(w.category)}{' '}
                            <span className="rule-id">{w.rule_id}</span>
                          </h3>
                          <p>{w.explanation}</p>
                          {w.reasons.length > 0 && (
                            <small>{w.reasons.map(human).join(' · ')}</small>
                          )}
                        </div>
                        <button
                          className="quiet-button"
                          onClick={() =>
                            context.openDetail({
                              ...calculationDetail(
                                `${human(w.category)} · ${w.rule_id}`,
                                item
                              ),
                              warning: w,
                            })
                          }
                        >
                          Evidence ›
                        </button>
                      </li>
                    );
                  })}
                </ul>
              )}
            </>
          );
        }}
      </LoadState>
    </section>
  );
}

export function PeerView({ context }: { context: ResearchContext }) {
  const load = useRows<Result<Peer>>(
    `/analysis-runs/${context.runId}/peer-comparisons`
  );
  const [metric, setMetric] = useState('');
  return (
    <section className="research-view">
      <LoadState load={load} name="peer comparisons">
        {(rows) => {
          const compatible = rows.filter((item) =>
            comparablePeer(item.result, context.basis, context.period)
          );
          const selected =
            compatible.find((r) => r.id === metric) ?? compatible[0];
          const p = selected?.result;
          const val = (value: Peer['target_value']) =>
            p ? financialValue(value, p.unit, p.currency) : '—';
          const cohorts = [
            ...new Map(
              rows.map(({ result: r }) => {
                const label = `${human(r.scope)} · ${r.reference_standard ?? 'Standard unconfirmed'} · ${r.currency} · ${dateLabel(r.period_end)}`;
                return [label, label];
              })
            ).values(),
          ];
          return (
            <>
              <ResearchTitle
                title="Peer benchmarking"
                meta={`${basisLabel(context.basis)} · ${dateLabel(context.period)}`}
              >
                {selected && (
                  <Select
                    label="Peer metric"
                    value={selected.id}
                    onChange={setMetric}
                  >
                    {compatible.map((item) => (
                      <option key={item.id} value={item.id}>
                        {metricName(item.result.metric_code)}
                        {item.result.target_company
                          ? ` · ${item.result.target_company}`
                          : ' · Cohort'}
                      </option>
                    ))}
                  </Select>
                )}
              </ResearchTitle>
              {!p || !selected ? (
                <>
                  <Empty>
                    No published comparison matches this company, period and
                    reporting basis.
                  </Empty>
                  {cohorts.length > 0 && (
                    <div className="cohort-availability">
                      <SectionTitle title="Published cohorts in this run" />
                      <p className="footnote">
                        Use the company, basis and period selectors to view a
                        matching cohort.
                      </p>
                      <ul>
                        {cohorts.map((label) => (
                          <li key={label}>{label}</li>
                        ))}
                      </ul>
                    </div>
                  )}
                </>
              ) : (
                <>
                  <div className="peer-summary">
                    <div>
                      <span>Comparable observations</span>
                      <strong>
                        {p.eligible_count} / {p.peers_requested}
                      </strong>
                      <Status status={p.comparison_quality} />
                    </div>
                    <div>
                      <span>Median {displayUnit(p.unit, p.currency)}</span>
                      <strong>{val(p.median_value)}</strong>
                    </div>
                    <div>
                      <span>
                        {p.target_company
                          ? 'Target rank · percentile'
                          : 'Rank · percentile'}
                      </span>
                      <strong>
                        {p.target_rank ?? '—'} ·{' '}
                        {p.target_percentile === null
                          ? '—'
                          : `${formatDecimal(p.target_percentile, 0, 1)}%`}
                      </strong>
                    </div>
                    <button
                      className="quiet-button"
                      onClick={() =>
                        context.openDetail({
                          label: `${metricName(p.metric_code)} peer comparison`,
                          resultId: selected.id,
                          observationIds: [
                            ...new Set(
                              p.included_peers.flatMap(
                                (row) => row.observation_ids
                              )
                            ),
                          ],
                        })
                      }
                    >
                      Comparison method ›
                    </button>
                  </div>
                  <div className="analytic-split">
                    <div>
                      <SectionTitle
                        title="Comparable companies"
                        meta={displayUnit(p.unit, p.currency)}
                      />
                      {p.included_peers.length ? (
                        <div className="table-wrap">
                          <table>
                            <thead>
                              <tr>
                                <th scope="col">Company</th>
                                <th scope="col">Period ended</th>
                                <th scope="col" className="numeric">
                                  Value
                                </th>
                                <th scope="col">Quality</th>
                              </tr>
                            </thead>
                            <tbody>
                              {p.included_peers.map((row) => (
                                <tr
                                  key={row.company}
                                  className={
                                    row.company === context.basis.company
                                      ? 'selected-row'
                                      : ''
                                  }
                                >
                                  <th scope="row">{row.company}</th>
                                  <td>{dateLabel(row.period_end)}</td>
                                  <td className="numeric">
                                    {row.observation_ids.length ? (
                                      <button
                                        className="table-value"
                                        aria-label={`${row.company} source evidence`}
                                        onClick={() =>
                                          context.openDetail({
                                            label: `${row.company} · ${metricName(p.metric_code)}`,
                                            observationIds: row.observation_ids,
                                          })
                                        }
                                      >
                                        {val(row.value)}
                                      </button>
                                    ) : (
                                      val(row.value)
                                    )}
                                  </td>
                                  <td>
                                    <Status status={row.data_quality} />
                                  </td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      ) : (
                        <Empty>
                          No company observations met the cohort restrictions.
                        </Empty>
                      )}
                    </div>
                    <aside className="research-aside">
                      <SectionTitle title="Distribution & restrictions" />
                      <dl className="peer-quartiles">
                        {(
                          [
                            ['Minimum', p.min_value],
                            ['Lower quartile', p.q1_value],
                            ['Median', p.median_value],
                            ['Upper quartile', p.q3_value],
                            ['Maximum', p.max_value],
                          ] as const
                        ).map(([label, value]) => (
                          <div key={label}>
                            <dt>{label}</dt>
                            <dd>{val(value)}</dd>
                          </div>
                        ))}
                      </dl>
                      {p.eligible_count < 3 && (
                        <p className="footnote">
                          Quartiles and percentile require at least three
                          comparable observations.
                        </p>
                      )}
                      <p className="footnote">
                        {p.unconfirmed_standard_included
                          ? 'This cohort permits unconfirmed standards.'
                          : 'This cohort requires a confirmed accounting standard.'}{' '}
                        Maximum period gap: {p.max_period_gap_days} days.
                      </p>
                      {p.excluded_peers.length > 0 && (
                        <details className="exclusions">
                          <summary>
                            Excluded companies ({p.excluded_peers.length})
                          </summary>
                          <ul>
                            {p.excluded_peers.map((e, i) => (
                              <li key={`${e.company}-${i}`}>
                                <strong>{e.company}</strong>
                                <p>{e.detail || human(e.reason)}</p>
                              </li>
                            ))}
                          </ul>
                        </details>
                      )}
                    </aside>
                  </div>
                </>
              )}
            </>
          );
        }}
      </LoadState>
    </section>
  );
}
