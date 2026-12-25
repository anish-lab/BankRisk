import { useState } from 'react';
import { Empty, SectionTitle, Select, Status } from './components';
import type {
  Field,
  Metric,
  Result,
  Statement,
  Trend,
  TrendSeries,
  YoYTrend,
} from './api';
import {
  basisLabel,
  dateLabel,
  fiscalYear,
  formatDecimal,
  formatRatio,
  human,
  moneyUnit,
  monetaryScale,
} from './format';
import {
  basisQuery,
  calculationDetail,
  displayUnit,
  fieldDetail,
  financialValue,
  HistoryPlot,
  LoadState,
  metricName,
  ResearchTitle,
  resultStatus,
  Segments,
  useRows,
  ValueLink,
} from './research';
import type { ResearchContext } from './research';
import { annualSlots, comparisonPeriods } from './selection';

const statements = [
  ['income_statement', 'Income statement'],
  ['balance_sheet', 'Balance sheet'],
  ['cash_flow', 'Cash flow'],
] as const;

export function StatementsView({
  context,
  groups,
  periods,
}: {
  context: ResearchContext;
  groups: Statement[];
  periods: string[];
}) {
  const [kind, setKind] = useState<string>('income_statement');
  const [windowSize, setWindowSize] = useState('4');
  const [starts, setStarts] = useState<Record<string, string>>({});
  const selected = groups.filter((g) => g.statement_type === kind);
  const columns = comparisonPeriods(
    periods,
    context.period,
    Number(windowSize)
  );
  const choices = columns.map((end) => {
    const candidates = selected.filter((g) => g.end === end);
    const choice = starts[`${kind}/${end}`];
    return {
      end,
      candidates,
      statement:
        candidates.length === 1
          ? candidates[0]
          : candidates.find((g) => (g.start ?? 'as-of') === choice),
    };
  });
  const rows = [
    ...new Set(
      choices.flatMap((c) => c.statement?.fields.map((f) => f.key.code) ?? [])
    ),
  ];
  const priority = [
    'revenue_operations',
    'total_income',
    'profit_before_tax',
    'profit_after_tax',
    'total_assets',
    'total_liabilities',
    'total_equity',
    'cash_flow_operations',
    'cash_flow_investing',
    'cash_flow_financing',
  ];
  const index = (code: string) =>
    priority.includes(code) ? priority.indexOf(code) : priority.length;
  rows.sort(
    (a, b) => index(a) - index(b) || metricName(a).localeCompare(metricName(b))
  );
  const values = (field?: Field) =>
    field?.value == null
      ? '—'
      : ['basic_eps', 'diluted_eps'].includes(field.key.code)
        ? `${formatDecimal(field.value)} / share`
        : formatDecimal(field.value, monetaryScale(context.basis.currency), 1);
  return (
    <section className="research-view">
      <ResearchTitle
        title="Financial statements"
        meta={`${basisLabel(context.basis)} · ${moneyUnit(context.basis.currency)} except per-share figures`}
      >
        <Select
          label="Comparison window"
          value={windowSize}
          onChange={setWindowSize}
        >
          <option value="2">2 periods</option>
          <option value="4">4 periods</option>
          <option value="6">6 periods</option>
        </Select>
      </ResearchTitle>
      <Segments
        label="Statement type"
        value={kind}
        options={statements}
        onChange={setKind}
      />
      {choices.some((c) => c.candidates.length > 1) && (
        <div className="context-choices">
          {choices
            .filter((c) => c.candidates.length > 1)
            .map((c) => (
              <Select
                key={c.end}
                label={`${fiscalYear(c.end)} reporting interval`}
                value={starts[`${kind}/${c.end}`] ?? ''}
                onChange={(value) =>
                  setStarts((old) => ({ ...old, [`${kind}/${c.end}`]: value }))
                }
              >
                <option value="">Select interval</option>
                {c.candidates.map((g) => (
                  <option key={g.start ?? 'as-of'} value={g.start ?? 'as-of'}>
                    {g.start
                      ? `${dateLabel(g.start)} to ${dateLabel(g.end)}`
                      : 'As of period end'}
                  </option>
                ))}
              </Select>
            ))}
        </div>
      )}
      {!rows.length ? (
        <Empty>
          No statement lines are available for these reporting intervals.
        </Empty>
      ) : (
        <div className="table-wrap">
          <table className="matrix-table">
            <thead>
              <tr>
                <th scope="col">Line item</th>
                {choices.map((c) => (
                  <th
                    key={c.end}
                    scope="col"
                    className={`numeric ${c.end === context.period ? 'current-column' : ''}`}
                  >
                    {dateLabel(c.end)}
                    {c.statement?.start && (
                      <small>From {dateLabel(c.statement.start)}</small>
                    )}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((code) => (
                <tr key={code}>
                  <th scope="row">{metricName(code)}</th>
                  {choices.map((c) => {
                    const field = c.statement?.fields.find(
                      (f) => f.key.code === code
                    );
                    return (
                      <td
                        key={c.end}
                        className={`numeric ${c.end === context.period ? 'current-column' : ''}`}
                      >
                        <ValueLink
                          value={values(field)}
                          status={field?.status ?? 'unavailable'}
                          label={`${metricName(code)}, ${dateLabel(c.end)} source evidence`}
                          onClick={
                            field
                              ? () =>
                                  context.openDetail(
                                    fieldDetail(metricName(code), field)
                                  )
                              : undefined
                          }
                        />
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="footnote research-note">
        Select an amount for its reported label, exact values and source. A dash
        denotes an unavailable value.
      </p>
    </section>
  );
}

export function RatiosView({ context }: { context: ResearchContext }) {
  const load = useRows<Result<Metric>>(
    `/analysis-runs/${context.runId}/ratios`,
    basisQuery(context)
  );
  const [category, setCategory] = useState('all');
  return (
    <section className="research-view">
      <ResearchTitle
        title="Financial ratios"
        meta={`${basisLabel(context.basis)} · Through ${dateLabel(context.period)}`}
      />
      <LoadState load={load} name="ratios">
        {(rows) => {
          const options = [
            ['all', 'All ratios'],
            ...[...new Set(rows.map((r) => r.result.category ?? 'other'))]
              .sort()
              .map((c) => [c, human(c)]),
          ] as [string, string][];
          const byPeriod = rows.filter((r) => r.result.end <= context.period);
          const periods = comparisonPeriods(
            byPeriod.map((r) => r.result.end),
            context.period
          );
          const filtered = byPeriod.filter(
            (r) =>
              category === 'all' || (r.result.category ?? 'other') === category
          );
          const groups = [
            ...new Set(filtered.map((r) => r.result.category ?? 'other')),
          ].sort();
          return (
            <>
              <Segments
                label="Ratio category"
                value={category}
                options={options}
                onChange={setCategory}
              />
              {!filtered.length ? (
                <Empty>
                  No ratios are available for this basis and category.
                </Empty>
              ) : (
                <div className="table-wrap">
                  <table className="matrix-table">
                    <thead>
                      <tr>
                        <th scope="col">Ratio</th>
                        {periods.map((p) => (
                          <th
                            scope="col"
                            key={p}
                            className={`numeric ${p === context.period ? 'current-column' : ''}`}
                          >
                            {dateLabel(p)}
                          </th>
                        ))}
                      </tr>
                    </thead>
                    {groups.map((group) => (
                      <tbody key={group}>
                        <tr className="group-row">
                          <th colSpan={periods.length + 1}>{human(group)}</th>
                        </tr>
                        {[
                          ...new Set(
                            filtered
                              .filter(
                                (r) => (r.result.category ?? 'other') === group
                              )
                              .map((r) => r.result.metric_code)
                          ),
                        ].map((code) => (
                          <tr key={code}>
                            <th scope="row">
                              {metricName(code)}
                              {filtered.some(
                                (r) =>
                                  r.result.metric_code === code &&
                                  r.result.is_proxy
                              ) && <small>Includes a proxy</small>}
                            </th>
                            {periods.map((p) => {
                              const candidates = filtered.filter(
                                (r) =>
                                  r.result.metric_code === code &&
                                  r.result.end === p
                              );
                              const item =
                                candidates.length === 1
                                  ? candidates[0]
                                  : undefined;
                              return (
                                <td
                                  key={p}
                                  className={`numeric ${p === context.period ? 'current-column' : ''}`}
                                >
                                  <ValueLink
                                    value={
                                      item
                                        ? financialValue(
                                            item.result.value,
                                            item.result.unit,
                                            context.basis.currency
                                          )
                                        : '—'
                                    }
                                    status={
                                      item
                                        ? resultStatus(item.result)
                                        : candidates.length > 1
                                          ? 'REVIEW_REQUIRED'
                                          : 'unavailable'
                                    }
                                    label={`${metricName(code)}, ${dateLabel(p)} calculation`}
                                    onClick={
                                      item
                                        ? () =>
                                            context.openDetail(
                                              calculationDetail(
                                                metricName(code),
                                                item
                                              )
                                            )
                                        : undefined
                                    }
                                  />
                                </td>
                              );
                            })}
                          </tr>
                        ))}
                      </tbody>
                    ))}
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

export function WorkingCapitalView({
  context,
  groups,
}: {
  context: ResearchContext;
  groups: Statement[];
}) {
  const [mode, setMode] = useState('working-capital');
  const [metric, setMetric] = useState('');
  const [point, setPoint] = useState('');
  const load = useRows<Result<Metric>>(
    `/analysis-runs/${context.runId}/${mode}`,
    basisQuery(context)
  );
  return (
    <section className="research-view">
      <ResearchTitle
        title="Working capital & cash flow"
        meta={`${basisLabel(context.basis)} · ${dateLabel(context.period)}`}
      />
      <Segments
        label="Operating performance view"
        value={mode}
        options={[
          ['working-capital', 'Working capital'],
          ['cash-flow', 'Cash flow'],
        ]}
        onChange={(value) => {
          setMode(value);
          setMetric('');
          setPoint('');
        }}
      />
      {mode === 'cash-flow' && (
        <div className="cash-summary">
          {[
            'cash_flow_operations',
            'cash_flow_investing',
            'cash_flow_financing',
          ].map((code) => {
            const matches = groups
              .filter(
                (g) =>
                  g.end === context.period && g.statement_type === 'cash_flow'
              )
              .flatMap((g) => g.fields.filter((f) => f.key.code === code));
            const field = matches.length === 1 ? matches[0] : undefined;
            return (
              <div key={code}>
                <span>{metricName(code)}</span>
                <ValueLink
                  value={
                    field
                      ? financialValue(
                          field.value,
                          'money',
                          context.basis.currency
                        )
                      : '—'
                  }
                  status={
                    field?.status ??
                    (matches.length > 1 ? 'REVIEW_REQUIRED' : 'unavailable')
                  }
                  label={`${metricName(code)} source evidence`}
                  onClick={
                    field
                      ? () =>
                          context.openDetail(
                            fieldDetail(metricName(code), field)
                          )
                      : undefined
                  }
                />
                <small>{moneyUnit(context.basis.currency)}</small>
              </div>
            );
          })}
        </div>
      )}
      <LoadState load={load} name={mode.replace('-', ' ')}>
        {(all) => {
          const rows = all.filter((r) => r.result.end <= context.period);
          const codes = [
            ...new Set(
              rows
                .filter((r) => r.result.unit !== 'pattern')
                .map((r) => r.result.metric_code)
            ),
          ];
          const selected = codes.includes(metric)
            ? metric
            : (codes.find((code) =>
                rows.some(
                  (r) =>
                    r.result.metric_code === code && r.result.value !== null
                )
              ) ?? codes[0]);
          const series = rows.filter((r) => r.result.metric_code === selected);
          const axis = comparisonPeriods(
            rows.map((r) => r.result.end),
            context.period,
            8
          );
          const activePeriod = axis.includes(point) ? point : context.period;
          const current = rows.filter((r) => r.result.end === activePeriod);
          return !rows.length ? (
            <Empty>No metrics are available on this reporting basis.</Empty>
          ) : (
            <div className="analytic-split">
              <div>
                <ResearchTitle
                  title="Operating history"
                  meta={
                    series[0] &&
                    displayUnit(series[0].result.unit, context.basis.currency)
                  }
                >
                  {selected && (
                    <Select
                      label="Chart metric"
                      value={selected}
                      onChange={setMetric}
                    >
                      {codes.map((code) => (
                        <option key={code} value={code}>
                          {metricName(code)}
                        </option>
                      ))}
                    </Select>
                  )}
                </ResearchTitle>
                {series[0] && (
                  <HistoryPlot
                    points={axis.map((end) => {
                      const matches = series.filter(
                        (r) => r.result.end === end
                      );
                      const item =
                        matches.length === 1 ? matches[0] : undefined;
                      return {
                        end,
                        value: item?.result.value ?? null,
                        status: item
                          ? resultStatus(item.result)
                          : 'unavailable',
                      };
                    })}
                    unit={series[0].result.unit}
                    currency={context.basis.currency}
                    selected={activePeriod}
                    onSelect={setPoint}
                  />
                )}
                <p className="footnote">
                  Select a year to inspect its metrics. Cash movement retains
                  the reported sign.
                </p>
              </div>
              <div>
                <SectionTitle
                  title="Metrics & efficiency"
                  meta={dateLabel(activePeriod)}
                />
                {!current.length ? (
                  <Empty>No results for this period.</Empty>
                ) : (
                  <div className="table-wrap">
                    <table>
                      <thead>
                        <tr>
                          <th scope="col">Metric</th>
                          <th scope="col" className="numeric">
                            Value
                          </th>
                          <th scope="col">Quality</th>
                        </tr>
                      </thead>
                      <tbody>
                        {current.map((item) => (
                          <tr key={item.id}>
                            <th scope="row">
                              <button
                                className="ratio-link"
                                onClick={() =>
                                  context.openDetail(
                                    calculationDetail(
                                      metricName(item.result.metric_code),
                                      item
                                    )
                                  )
                                }
                              >
                                {metricName(item.result.metric_code)}
                              </button>
                            </th>
                            <td className="numeric">
                              {item.result.pattern_label
                                ? human(item.result.pattern_label)
                                : financialValue(
                                    item.result.value,
                                    item.result.unit,
                                    context.basis.currency
                                  )}
                              {item.result.unit === 'money' &&
                                item.result.value !== null && (
                                  <small>
                                    {' '}
                                    {moneyUnit(context.basis.currency)}
                                  </small>
                                )}
                            </td>
                            <td>
                              <Status status={resultStatus(item.result)} />
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            </div>
          );
        }}
      </LoadState>
    </section>
  );
}

function trendUnit(code: string) {
  if (code === 'dso') return 'days';
  if (code === 'current_ratio') return 'ratio';
  if (
    code.includes('margin') ||
    ['employee_cost_ratio', 'roe_total_equity'].includes(code)
  )
    return 'percent';
  return 'money';
}

export function TrendsView({
  context,
  periods,
}: {
  context: ResearchContext;
  periods: string[];
}) {
  const load = useRows<Trend>(
    `/analysis-runs/${context.runId}/trends`,
    basisQuery(context)
  );
  const [metric, setMetric] = useState('revenue_operations');
  const [point, setPoint] = useState('');
  return (
    <section className="research-view">
      <LoadState load={load} name="historical trends">
        {(rows) => {
          const series = rows.filter(
            (r): r is TrendSeries => r.kind === 'series'
          );
          const active =
            series.find((s) => s.result.metric_code === metric) ?? series[0];
          const code = active?.result.metric_code ?? '';
          const unit = trendUnit(code);
          const points = active?.result.points ?? [];
          const dates = annualSlots(
            [...periods, ...points.map((p) => p.end)].filter(
              (date) => date <= context.period
            )
          );
          const selected = dates.includes(point) ? point : context.period;
          const yoy = rows
            .filter((r): r is YoYTrend => r.kind === 'yoy')
            .filter((r) => r.result.metric_code === code);
          const cagr = rows
            .filter((r) => r.kind === 'cagr')
            .filter((r) => r.result.metric_code === code)
            .sort((a, b) => b.result.end_end.localeCompare(a.result.end_end));
          const growth = cagr.find((r) => r.result.end_end === selected);
          return (
            <>
              <ResearchTitle
                title="Historical trends"
                meta={`${basisLabel(context.basis)} · Through ${dateLabel(context.period)}`}
              >
                {active && (
                  <Select
                    label="Trend metric"
                    value={code}
                    onChange={(value) => {
                      setMetric(value);
                      setPoint('');
                    }}
                  >
                    {series.map((s) => (
                      <option
                        key={s.result.metric_code}
                        value={s.result.metric_code}
                      >
                        {metricName(s.result.metric_code)}
                      </option>
                    ))}
                  </Select>
                )}
              </ResearchTitle>
              {!active ? (
                <Empty>No historical series for this reporting basis.</Empty>
              ) : (
                <>
                  <div className="trend-heading">
                    <h3>{metricName(code)}</h3>
                    <span>{displayUnit(unit, context.basis.currency)}</span>
                  </div>
                  <HistoryPlot
                    unit={unit}
                    currency={context.basis.currency}
                    selected={selected}
                    onSelect={setPoint}
                    points={dates.map((end) => {
                      const p = points.find((item) => item.end === end);
                      return {
                        end,
                        value: p?.value ?? null,
                        status: p ? resultStatus(p) : 'unavailable',
                      };
                    })}
                  />
                  <p className="footnote research-note">
                    Dashes mark reporting periods without a value. The chart
                    does not interpolate these periods.
                  </p>
                  <div className="analytic-split trend-details">
                    <div>
                      <SectionTitle title="Period history" />{' '}
                      <div className="table-wrap">
                        <table>
                          <thead>
                            <tr>
                              <th scope="col">Period ended</th>
                              <th scope="col" className="numeric">
                                Value
                              </th>
                              <th scope="col" className="numeric">
                                YoY
                              </th>
                              <th scope="col">Quality</th>
                            </tr>
                          </thead>
                          <tbody>
                            {[...dates].reverse().map((end) => {
                              const p = points.find((item) => item.end === end);
                              const change = yoy.find(
                                (r) => r.result.current_end === end
                              )?.result;
                              const comparison =
                                change?.percent_status === 'COMPUTED' &&
                                change.percent_change !== null
                                  ? formatRatio(
                                      change.percent_change,
                                      'percent'
                                    )
                                  : change?.loss_outcome &&
                                      change.loss_outcome !== 'not_applicable'
                                    ? human(change.loss_outcome)
                                    : change?.bps_change != null
                                      ? `${formatDecimal(change.bps_change, 0, 2)} bp`
                                      : '—';
                              return (
                                <tr
                                  className={
                                    end === selected ? 'selected-row' : ''
                                  }
                                  key={end}
                                >
                                  <th scope="row">
                                    <button
                                      className="ratio-link"
                                      onClick={() => setPoint(end)}
                                    >
                                      {dateLabel(end)}
                                    </button>
                                  </th>
                                  <td className="numeric">
                                    {p ? (
                                      <ValueLink
                                        value={financialValue(
                                          p.value,
                                          unit,
                                          context.basis.currency
                                        )}
                                        label={`${dateLabel(end)} source evidence`}
                                        onClick={
                                          p.observation_ids.length
                                            ? () =>
                                                context.openDetail({
                                                  label: metricName(code),
                                                  observationIds:
                                                    p.observation_ids,
                                                })
                                            : undefined
                                        }
                                      />
                                    ) : (
                                      '—'
                                    )}
                                  </td>
                                  <td className="numeric">
                                    {comparison}
                                    {comparison !== '—' &&
                                      change?.data_quality ===
                                        'provisional' && (
                                        <small>Provisional</small>
                                      )}
                                  </td>
                                  <td>
                                    <Status
                                      status={
                                        p ? resultStatus(p) : 'unavailable'
                                      }
                                    />
                                  </td>
                                </tr>
                              );
                            })}
                          </tbody>
                        </table>
                      </div>
                    </div>
                    <aside className="research-aside">
                      <SectionTitle
                        title="Compound annual growth"
                        meta={fiscalYear(selected)}
                      />
                      {growth ? (
                        <div className="growth-readout">
                          <ValueLink
                            value={formatRatio(growth.result.value, 'percent')}
                            status={resultStatus(growth.result)}
                            label="CAGR calculation evidence"
                            onClick={() =>
                              context.openDetail(
                                calculationDetail(
                                  'Compound annual growth',
                                  growth
                                )
                              )
                            }
                          />
                          <p>
                            {dateLabel(growth.result.start_end)} to{' '}
                            {dateLabel(growth.result.end_end)}
                          </p>
                          {growth.result.reasons.length > 0 && (
                            <p className="footnote">
                              {growth.result.reasons.map(human).join(' · ')}
                            </p>
                          )}
                        </div>
                      ) : (
                        <>
                          <Empty>
                            No CAGR result ends in the selected period.
                          </Empty>
                          {cagr.length > 0 && (
                            <p className="footnote">
                              Published end{' '}
                              {cagr.length === 1 ? 'date' : 'dates'}:{' '}
                              {[...new Set(cagr.map((r) => r.result.end_end))]
                                .map(dateLabel)
                                .join(', ')}
                              . Select the matching reporting period to inspect
                              the calculation.
                            </p>
                          )}
                        </>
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
