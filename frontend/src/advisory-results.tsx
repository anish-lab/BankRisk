import { useState } from 'react';
import type { ReactNode } from 'react';
import type {
  Alternative, Candidate, CandidateDetail, Check, Counterfactual, Diagnostics,
  FinanceResult, Frontier, RunDetail, Terms,
} from './advisory-api';
import {
  allocationParts, allocationTotal, axes, constraintLabel, decimalDifference, displayUnit, financingApplicability,
  isPareto, money, percent, plotPoints, ratio, statusLabels,
} from './advisory-format';
import type { Axis } from './advisory-format';
import { Empty, Select } from './components';
import { dateLabel, formatExactAmount, human } from './format';

export const kindNames = {
  deal_structuring: 'Deal structuring',
  counterfactual_credit: 'Counterfactual advisor',
  corporate_financing: 'Corporate financing',
} as const;

export function State({ status }: { status: string }) {
  return <span className={`adv-status adv-${status}`}>{statusLabels[status as keyof typeof statusLabels] ?? human(status)}</span>;
}
export const amount = (run: RunDetail, value?: string | null) => money(value, run.currency, run.amount_unit);
const exact = (value: string | null | undefined) => value == null ? 'Unavailable' : formatExactAmount(value);
const checkMetric = (run: RunDetail, name: string, value: string | null) => {
  if (['dscr', 'interest_coverage', 'leverage'].includes(name)) return ratio(value);
  if (['min_raroc', 'min_rate', 'max_rate', 'ownership_dilution', 'maturity_concentration',
    'min_collateral_coverage', 'max_maturity_share'].includes(name)) return percent(value);
  if (['max_tenure', 'loan_eligibility', 'bond_eligibility', 'equity_eligibility'].includes(name)) return exact(value);
  return amount(run, value);
};

export function Ledger({ entries }: { entries: [string, ReactNode][] }) {
  return <dl className="adv-ledger">{entries.map(([label, value]) =>
    <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>;
}

export function CountStrip({ run, diagnostics }: { run: RunDetail; diagnostics: Diagnostics }) {
  return <div className="adv-count-strip">
    <div><span>Search coverage</span><strong>{run.evaluated} / {exact(run.total_search_space)}</strong>
      <small>{percent(diagnostics.coverage, 1)} evaluated{run.truncated ? ' · Truncated' : ''}</small></div>
    {Object.entries(run.counts).map(([status, count]) => <div key={status}>
      <State status={status} /><strong>{count}</strong>
    </div>)}
    <div><span>Maximum feasible net funding</span><strong>{amount(run, run.maximum_feasible_net_funding)}</strong></div>
  </div>;
}

function tick(run: RunDetail, axis: Axis, raw: string) {
  return axes[axis].measure === 'percent' ? percent(raw, 1) : amount(run, raw);
}

export function DealPlot({ run, rows, frontier, onSelect, selected }: {
  run: RunDetail; rows: Candidate[]; frontier: Frontier; onSelect: (item: Candidate) => void; selected: number | null;
}) {
  const [xKey, setX] = useState<Axis>('borrower_or_debt_cost');
  const [yKey, setY] = useState<Axis>('bank_raroc');
  const [active, setActive] = useState<Candidate | null>(null);
  const points = plotPoints(rows, xKey, yKey);
  const { min, max } = Math;
  const x0 = min(...points.map((p) => p.x)), x1 = max(...points.map((p) => p.x));
  const y0 = min(...points.map((p) => p.y)), y1 = max(...points.map((p) => p.y));
  const xs = (value: number) => x0 === x1 ? 330 : 118 + (value - x0) / (x1 - x0) * 437;
  const ys = (value: number) => y0 === y1 ? 68 : 121 - (value - y0) / (y1 - y0) * 94;
  const unit = (axis: Axis) => axes[axis].measure === 'percent' ? '%' : displayUnit(run.currency, run.amount_unit);
  return <section className="adv-plot">
    <div className="adv-section-head"><div><h3>{axes[yKey].label} vs. {axes[xKey].label.toLowerCase()}</h3>
      <small>Vertical · {unit(yKey)} &nbsp; / &nbsp; Horizontal · {unit(xKey)}</small></div>
      <div className="adv-inline">
        <Select label="Horizontal axis" value={xKey} onChange={(value) => { setX(value as Axis); setActive(null); }}>
          {Object.entries(axes).map(([value, meta]) => <option key={value} value={value}>{meta.label}</option>)}
        </Select>
        <Select label="Vertical axis" value={yKey} onChange={(value) => { setY(value as Axis); setActive(null); }}>
          {Object.entries(axes).map(([value, meta]) => <option key={value} value={value}>{meta.label}</option>)}
        </Select>
      </div>
    </div>
    {points.length ? <svg viewBox="0 0 612 153" aria-label="Financial candidate scatter plot" className="adv-svg">
      {[0, 1, 2, 3].map((i) => {
        const yValue = y0 + (y1 - y0) * (i / 3);
        const xValue = x0 + (x1 - x0) * (i / 3);
        return <g key={i} className="adv-chart-axis">
          {(y0 !== y1 || i === 0) && <><line x1={104} x2={580} y1={ys(yValue)} y2={ys(yValue)} />
            <text x={94} y={ys(yValue) + 4} textAnchor="end">{tick(run, yKey, String(yValue))}</text></>}
          {(x0 !== x1 || i === 0) && <text x={xs(xValue)} y={143} textAnchor="middle">{tick(run, xKey, String(xValue))}</text>}
        </g>;
      })}
      {points.map(({ row, x, y }) => {
        const pareto = isPareto(row.ordinal, frontier);
        const label = `Candidate ${row.ordinal} · ${statusLabels[row.status]}${pareto ? ' · Pareto' : ''} · ${tick(run, xKey, row[xKey]!)} · ${tick(run, yKey, row[yKey]!)}`;
        return <g key={row.ordinal}>
          {pareto && <circle className="adv-frontier-ring" cx={xs(x)} cy={ys(y)} r={8.5} aria-hidden="true" />}
          {selected === row.ordinal && <text className="adv-point-label" x={xs(x)} y={ys(y) - 12} textAnchor="middle">#{row.ordinal}</text>}
          <circle role="button" tabIndex={0} aria-label={label} aria-pressed={selected === row.ordinal}
          className={`adv-point adv-${row.status}${pareto ? ' pareto' : ''}${selected === row.ordinal ? ' selected' : ''}`}
          cx={xs(x)} cy={ys(y)} r={5}
          onMouseEnter={() => setActive(row)} onMouseLeave={() => setActive(null)}
          onFocus={() => setActive(row)} onBlur={() => setActive(null)} onClick={() => onSelect(row)}
          onKeyDown={(event) => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); onSelect(row); } }}>
          <title>{label}</title>
        </circle></g>;
      })}
    </svg> : <Empty>No candidates have both selected measures available.</Empty>}
    <div className="adv-plot-caption">
      {active ? <span role="status">Candidate {active.ordinal} · {tick(run, xKey, active[xKey]!)} · {tick(run, yKey, active[yKey]!)}</span>
        : <span>{points.length} plotted{points.length < rows.length ? ` · ${rows.length - points.length} missing measures` : ''} · Candidate ledger below</span>}
      <div aria-label="Plot legend" className="adv-plot-legend">{['pareto', 'feasible', 'incomplete', 'infeasible', 'invalid'].map((status) =>
        <span key={status} className={`adv-${status}`}><i />{status === 'pareto' ? 'Pareto ring' : human(status)}</span>)}</div>
    </div>
  </section>;
}

function dealTerms(details: CandidateDetail) {
  const item = details.result;
  const core = 'candidate' in item ? item.candidate : item;
  return 'terms' in core ? core.terms : null;
}

export function Alternatives({ run, selections, details, onSelect }: {
  run: RunDetail; selections: Alternative[]; details: CandidateDetail[];
  onSelect: (ordinal: number, group: Candidate['group']) => void;
}) {
  const grouped = new Map<string, Alternative[]>();
  for (const item of selections) {
    const key = `${item.group}:${item.candidate_ordinal}`;
    const group = grouped.get(key) ?? [];
    group.push(item);
    grouped.set(key, group);
  }
  return <section className="adv-alternatives">
    <div className="adv-section-head"><h3>Selected alternatives</h3></div>
    {selections.length ? <ul>{Array.from(grouped, ([key, items]) => {
      const item = items[0];
      const selected = details.find(({ summary }) => summary.ordinal === item.candidate_ordinal && summary.group === item.group);
      const contract = selected ? dealTerms(selected) : null;
      const binding = [...new Set(items.flatMap((pick) => pick.binding_constraints))];
      return <li key={key}>
        <button type="button" className="adv-link" onClick={() => onSelect(item.candidate_ordinal, item.group)}>
          <strong>{items.map((pick) => human(pick.purpose)).join(' · ')}</strong><span>#{item.candidate_ordinal} ↗</span>
        </button>
        {contract && <small>{amount(run, contract.principal)} principal · {percent(contract.annual_interest_rate)} rate · {contract.tenure_months} months</small>}
        {selected && <small>{run.advisory_type === 'corporate_financing' ? 'Debt cost' : 'Financing cost'} {amount(run, selected.summary.borrower_or_debt_cost)}
          {run.advisory_type !== 'corporate_financing' && ` · Annualized RAROC ${percent(selected.summary.bank_raroc)}`}</small>}
        {binding.length > 0 && <small>Binding · {binding.map(constraintLabel).join(' · ')}</small>}
      </li>;
    })}</ul> : <p className="adv-warning">No feasible alternatives in this search.</p>}
  </section>;
}

export function AllocationBar({ allocation }: { allocation: Candidate['allocation'] }) {
  if (!allocation) return <span>Unavailable</span>;
  const parts = allocationParts(allocation);
  const total = allocationTotal(allocation);
  return <div className="adv-allocation">
    {total === '1' ? <div className="adv-allocation-bar" aria-hidden="true">{parts.map(({ name, fraction }) =>
      <span key={name} className={`adv-share-${name}`} style={{ width: `${fraction * 100}%` }} />)}</div>
      : <div className="adv-warning">{total == null ? 'Allocation total unavailable' : `Invalid allocation · ${percent(total)} total, 100% required`}</div>}
    <div>{parts.length ? parts.map(({ name, value }) => `${human(name)} ${percent(value, 0)}`).join(' · ') : 'No allocation'}</div>
  </div>;
}

const terms = (run: RunDetail, item: Terms | null): [string, ReactNode][] => [
  ['Principal', amount(run, item?.principal)], ['Fixed lending rate', percent(item?.annual_interest_rate)],
  ['Tenure', item ? `${item.tenure_months} months` : 'Unavailable'],
  ['Repayment', item ? `${human(item.structure)} · ${human(item.frequency)}` : 'Unavailable'],
  ['Principal grace', item ? `${item.grace_periods} periods` : 'Unavailable'],
  ['Upfront fee', amount(run, item?.upfront_fee)], ['Annual commitment fee', amount(run, item?.annual_commitment_fee)],
];

export function CheckTable({ run, checks }: { run: RunDetail; checks: Check[] }) {
  if (!checks.length) return <Empty>No constraint results for this candidate.</Empty>;
  return <div className="adv-table-scroll"><table className="credit-table">
    <thead><tr><th>Constraint</th><th>Scenario / period</th><th className="numeric">Threshold</th><th className="numeric">Actual</th>
      <th className="numeric">Headroom</th><th>Result</th></tr></thead>
    <tbody>{checks.map((row, i) => <tr key={`${row.name}-${i}`}><td>{constraintLabel(row.name)}</td>
      <td title={row.context ?? undefined}>{row.context ? constraintLabel(`@${row.context}`).replace(/^ · /, '') : '—'}</td>
      <td className="numeric">{row.relation === 'minimum' ? '≥' : '≤'} {checkMetric(run, row.name, row.limit)}</td>
      <td className="numeric">{checkMetric(run, row.name, row.actual)}</td>
      <td className="numeric">{checkMetric(run, row.name, row.headroom)}</td><td><State status={row.status} /></td></tr>)}</tbody>
  </table></div>;
}

const applicable = (applies: boolean | null, value: string) => applies === false ? 'Not applicable' : value;
function FinanceDetail({ run, item, allocation }: { run: RunDetail; item: FinanceResult; allocation: Candidate['allocation'] }) {
  const { debt, equity } = financingApplicability(allocation);
  return <>
    <Ledger entries={[
      ['Gross capital raised', amount(run, item.gross_raised)], ['Net funding proceeds', amount(run, item.net_usable_proceeds)],
      ['Funding coverage', percent(item.funding_coverage)], ['Contractual financing outflows', amount(run, item.total_contractual_financing_outflows)],
      ['Funding headroom / shortfall', amount(run, item.checks.find((check) => check.name === 'net_funding')?.headroom)],
      ['Contractual debt financing cost', applicable(debt, amount(run, item.debt_financing_cost))],
      ['Effective borrowing yield', applicable(debt, percent(item.effective_annual_borrowing_cost))],
      ['Equity dilution', applicable(equity, percent(item.dilution))],
      ['Required investor return', applicable(equity, percent(item.equity?.required_return))],
      ['Indicative equity charge', applicable(equity, amount(run, item.equity?.indicative_annual_equity_charge))],
      ['Residual debt at comparison end', applicable(debt, amount(run, item.residual_debt_at_comparison_end))],
      ['PV of debt with residual', applicable(debt, amount(run, item.pv_debt_outflows_including_residual))],
      ['Peak maturity concentration', applicable(debt, percent(item.maturity_concentration))], ['Indicative new-money WACC', percent(item.wacc?.wacc)],
    ]} />
    <details><summary>Instrument proceeds and issuance charges</summary>
      <Ledger entries={(['loan', 'bond', 'equity'] as const).flatMap((name) => {
        const leg = item[name];
        if (!leg) return [];
        return [[`${human(name)} gross`, amount(run, leg.gross_proceeds)], [`${human(name)} issuance cost`, amount(run, leg.issuance_cost)],
          [`${human(name)} net`, amount(run, leg.net_proceeds)]] as [string, ReactNode][];
      })} />
    </details>
    <details><summary>Cash resilience and forecast reconciliation</summary>
      <div className="adv-table-scroll"><table className="credit-table">
        <thead><tr><th>Scenario</th><th>Year ended</th><th className="numeric">Closing cash</th><th className="numeric">Principal paid</th>
          <th className="numeric">Refinancing gap</th><th>Reconciliation differences</th></tr></thead>
        <tbody>{item.years.map((year) => <tr key={`${year.scenario}-${year.end}`}><td>{year.scenario}</td><td>{dateLabel(year.end)}</td>
          <td className="numeric">{amount(run, year.balance_sheet.cash)}</td><td className="numeric">{amount(run, year.principal_paid)}</td>
          <td className="numeric">{amount(run, year.annual_refinancing_gap)}</td><td>
            {Object.entries(year.reconciliations).map(([name, value]) => <div key={name}>{human(name)} · {amount(run, value)}</div>)}</td></tr>)}</tbody>
      </table></div>
    </details>
  </>;
}

function CounterfactualDetail({ run, item, compact = false }: { run: RunDetail; item: Counterfactual; compact?: boolean }) {
  const change = (lever: string, value: string | null) => lever === 'annual_interest_rate' || lever === 'collateral_share'
    ? percent(value) : lever === 'principal' || lever.includes('fee') ? amount(run, value) : value == null ? 'Unavailable' : human(String(value));
  return <>
    <Ledger entries={[
      ...(!compact ? [
        ['Original funding requirement', amount(run, item.original_funding_requirement)],
        ['Combined net funding', amount(run, item.combined_net_funding)],
      ] as [string, ReactNode][] : []),
      ['Changes', item.changes.length ? item.changes.map((v) => <div key={v.lever}>{human(v.lever)} · {change(v.lever, v.original)} → {change(v.lever, v.revised)}</div>) : 'Operational scenario'],
      ['Resolved', item.resolved.map(constraintLabel).join(' · ') || 'None'],
      ['Remaining failures', item.remaining_failed.map(constraintLabel).join(' · ') || 'None'],
      ['New failures', item.newly_failed.map(constraintLabel).join(' · ') || 'None'],
      ['Still unavailable', item.remaining_unavailable.map(constraintLabel).join(' · ') || 'None'],
      ['Newly unavailable', item.newly_unavailable.map(constraintLabel).join(' · ') || 'None'],
      ...(item.operational_case ? [['Operational case', String(item.operational_case.name ?? ''),] as [string, ReactNode]] : []),
    ]} />
    {item.operational_case && <details><summary>Hypothetical intervention assumptions</summary><pre>{JSON.stringify(item.operational_case, null, 2)}</pre></details>}
  </>;
}

export function Comparison({ run, items }: { run: RunDetail; items: CandidateDetail[] }) {
  const original = items[0].summary.group === 'original' && 'candidate' in items[1].result;
  const values = items.map(({ summary, result }, index) => {
    const contract = dealTerms(items[index]);
    const core = 'candidate' in result ? result.candidate : result;
    return [contract?.principal, contract?.annual_interest_rate, contract ? String(contract.tenure_months) : null,
      summary.net_funding, 'funding_status' in core ? core.funding_status : null, summary.borrower_or_debt_cost,
      summary.bank_raroc, summary.bank_economic_profit, summary.expected_credit_loss, summary.dilution];
  });
  const financing = run.advisory_type === 'corporate_financing';
  const metrics = ['Principal', 'Fixed lending rate', 'Tenure', 'Net funding', 'Funding coverage',
    financing ? 'Contractual debt financing cost' : 'Financing cost', 'Annualized RAROC', 'Economic profit',
    'Expected credit loss', 'Equity dilution'];
  const show = (value: string | null | undefined, index: number, delta = false) => {
    if (value == null) return 'Unavailable';
    if (index === 1 || index === 6 || index === 9) return delta ? `${percent(value).slice(0, -1)} pp` : percent(value);
    if (index === 2) return `${value} months`;
    if (index === 4) return human(value);
    return amount(run, value);
  };
  return <div className="adv-table-scroll adv-aligned"><table className="credit-table">
    <thead><tr><th>Measure</th>{items.map(({ summary }) => <th key={`${summary.group}:${summary.ordinal}`}>
      {summary.group === 'original' ? 'Original proposal' : `${original ? 'Revised ' : ''}Candidate #${summary.ordinal}`}</th>)}
      {original && <th>Change</th>}</tr></thead>
    <tbody><tr><th scope="row">Feasibility</th>{items.map(({ summary }) =>
      <td key={`${summary.group}:${summary.ordinal}`}><State status={summary.status} /></td>)}{original && <td>—</td>}</tr>
      {metrics.map((label, index) => {
        const row = values.map((item) => item[index]);
        if (row.every((value) => value == null)) return null;
        const difference = original && index !== 4 ? decimalDifference(row[1], row[0]) : null;
        const differs = row.slice(1).some((value) => value != null && row[0] != null &&
          (index === 4 ? value !== row[0] : decimalDifference(value, row[0]) !== '0'));
        return <tr key={label} className={differs ? 'adv-difference' : undefined}><th scope="row">{label}</th>
          {row.map((value, column) => {
            const { debt, equity, loan } = financingApplicability(items[column].summary.allocation);
            const applies = index === 5 ? debt : index === 9 ? equity : index >= 6 ? loan : null;
            return <td key={column} title={applies === false ? undefined : value ?? undefined}>
              {applicable(applies, show(value, index))}</td>;
          })}
          {original && <td title={difference ?? undefined}>{index === 4 ? '—' : difference == null ? 'Unavailable'
            : `${difference !== '0' && !difference.startsWith('-') ? '+' : ''}${show(difference, index, true)}`}</td>}</tr>;
      })}
    </tbody></table>
    {original && 'candidate' in items[1].result && <CounterfactualDetail run={run} item={items[1].result} compact />}
  </div>;
}

export function CandidatePanel({ run, details, onEvidence, compared }: { run: RunDetail; details: CandidateDetail; onEvidence: () => void; compared: boolean }) {
  const row = details.summary;
  const item = details.result;
  const core = 'candidate' in item ? item.candidate : item;
  const heading = row.group === 'original' ? 'Original proposal' : `${row.group === 'operational' ? 'Operational case' : 'Candidate'} ${row.ordinal}`;
  return <article className="adv-candidate-panel">
    <div className="adv-section-head"><h4>{heading}</h4><State status={row.status} /></div>
    {row.allocation && <AllocationBar allocation={row.allocation} />}
    {!compared && 'terms' in core && <Ledger entries={terms(run, core.terms).slice(0, 3)} />}
    {!compared && run.advisory_type !== 'corporate_financing' && <Ledger entries={[
      ['Net funding', amount(run, row.net_funding)], ['Financing cost', amount(run, row.borrower_or_debt_cost)],
      ['Annualized RAROC', percent(row.bank_raroc)], ['Economic profit', amount(run, row.bank_economic_profit)],
      ['Expected credit loss', amount(run, row.expected_credit_loss)],
      ...('funding_status' in core ? [['Funding status', core.funding_status ? human(core.funding_status) : 'Unavailable'] as [string, ReactNode]] : []),
    ]} />}
    {'candidate' in item && (!compared || row.group === 'operational') && <CounterfactualDetail run={run} item={item} />}
    {'terms' in core && <>
      <details><summary>Contractual terms</summary><Ledger entries={terms(run, core.terms)} /></details>
      <details><summary>Borrower affordability by period</summary>
        {core.affordability.length ? <div className="adv-table-scroll"><table className="credit-table"><thead><tr>
          <th>Scenario</th><th>Period</th><th>DSCR</th><th>Leverage</th><th>Cash after service</th></tr></thead>
          <tbody>{core.affordability.flatMap((block) => block.years).map((year) =>
            <tr key={`${year.scenario_name}-${year.end}`}><td>{year.scenario_name}</td><td>{dateLabel(year.end)}</td>
              <td>{ratio(year.dscr)}</td><td>{ratio(year.post_loan_debt_to_ebitda_proxy)}</td><td>{amount(run, year.cash_after_proposed_service)}</td></tr>)}
          </tbody></table></div> : <Empty>Affordability unavailable.</Empty>}
      </details>
    </>}
    {'gross_raised' in core && <FinanceDetail run={run} item={core} allocation={row.allocation} />}
    {core.invalid_reason && <p className="adv-warning">{core.invalid_reason}</p>}
    {core.missing.length > 0 && <details><summary>Missing information ({core.missing.length})</summary><ul>{core.missing.map((label, i) => <li key={i}>{human(label)}</li>)}</ul></details>}
    <details><summary>Constraint checks and headroom</summary><CheckTable run={run} checks={core.checks} /></details>
    <button className="adv-link" type="button" onClick={onEvidence}>Inspect run evidence ↗</button>
  </article>;
}

export function ConstraintReview({ run, diagnostics }: { run: RunDetail; diagnostics: Diagnostics }) {
  if (!diagnostics.constraint_diagnostics.length && !diagnostics.information_requests.length) return <Empty>No unresolved original-proposal checks.</Empty>;
  return <section className="adv-constraint-review">
    <h3>Original proposal diagnostics</h3>
    <div className="adv-table-scroll"><table className="credit-table"><thead><tr>
      <th>Check · scenario / year</th><th className="numeric">Required</th><th className="numeric">Actual</th><th className="numeric">Shortfall</th><th className="numeric">Relative</th>
    </tr></thead><tbody>{diagnostics.constraint_diagnostics.map((row, i) => <tr key={i}>
      <td>{human(row.check.name)}<small>{[row.scenario, row.period_end].filter(Boolean).join(' · ')}</small>
        {row.unavailable_reason && <small>{row.unavailable_reason}</small>}</td>
      <td className="numeric">{checkMetric(run, row.check.name, row.check.limit)}</td>
      <td className="numeric">{checkMetric(run, row.check.name, row.check.actual)}</td>
      <td className="numeric">{checkMetric(run, row.check.name, row.absolute_shortfall)}</td>
      <td className="numeric">{percent(row.relative_shortfall)}</td>
    </tr>)}</tbody></table></div>
    {diagnostics.isolated_requirements.length > 0 && <details open><summary>Isolated mathematical requirements</summary>
      <p>Review these changes against the fully re-evaluated alternatives.</p>
      <Ledger entries={diagnostics.isolated_requirements.map((item, index) => [
        `${human(item.action)}${item.context ? ` · ${item.context}` : ''} · ${index + 1}`,
        <span title={item.methodology}>{item.unit === 'rate fraction' ? percent(item.amount) : amount(run, item.amount)}</span>,
      ])} />
    </details>}
    {diagnostics.information_requests.length > 0 && <details open><summary>Prioritized information requests</summary>
      <ol>{diagnostics.information_requests.map((item) => <li key={item.code}>
        <strong>{item.evidence_requested}</strong><p>{item.why_it_matters}</p>
        <small>{item.blocked_checks} blocked checks · {item.blocks.map(human).join(' · ')}</small>
      </li>)}</ol>
    </details>}
  </section>;
}

export function MissingEvidence({ diagnostics, compact = false }: { diagnostics: Diagnostics; compact?: boolean }) {
  const entries = Object.entries(diagnostics.missing_counts).sort((a, b) => b[1] - a[1]);
  if (!entries.length) return null;
  return <>
    {compact && <p>Missing evidence · {entries.slice(0, 3).map(([label]) => human(label)).join(' · ')}</p>}
    <details className="adv-missing" open={!compact}>
      <summary>Missing information · {entries.length} identified items</summary>
      <ul>{entries.map(([label, count]) => <li key={label}><span>{constraintLabel(label)}</span><strong>{count}</strong></li>)}</ul>
    </details>
  </>;
}
