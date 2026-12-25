import type { Company } from './api';
import type { AmountUnit, CreditConfig, CreditRunDetail } from './credit-api';
import {
  displayUnitInfo,
  formatBpsDiff,
  formatMoneyExactTooltip,
  formatMoneyScaled,
  formatPercentValue,
  inputUnitLabel,
} from './credit-api';
import { dateLabel, formatDecimal, human } from './format';

export function CreditMemorandum({
  company,
  config,
  run,
}: {
  company: Company;
  config: CreditConfig | null;
  run: CreditRunDetail;
}) {
  const ca = run.credit_assessment;
  const loan = run.loan_schedule;
  const aff = run.affordability;
  const risk = run.credit_risk;
  const pricing = run.pricing;
  const rec = run.recommendation;
  const ccy = run.currency;
  const unit: AmountUnit = run.evidence.amount_unit ?? 'units';
  const unitInfo = displayUnitInfo(ccy, unit);
  const money = (val: string | null | undefined, digits = 2) =>
    formatMoneyScaled(val, ccy, unit, digits);
  const tip = (val: string | null | undefined) =>
    formatMoneyExactTooltip(val, ccy, unit);
  const pinnedVer = run.evidence.config_version ?? config?.current_version ?? null;
  const prof = pricing?.proposed_profitability ?? null;

  return (
    <div className="credit-shell">
      <div className="credit-actions no-print" style={{ marginTop: 0 }}>
        <button
          type="button"
          className="credit-btn primary"
          onClick={() => window.print()}
        >
          Print / Save as PDF (A4)
        </button>
        <span className="modeling-meta" style={{ marginBottom: 0 }}>
          Deterministic memorandum bound to immutable run <code>{run.id.slice(0, 8)}</code>
          {pinnedVer != null ? ` (config v${pinnedVer})` : ''} · Monetary unit:{' '}
          <strong>{unitInfo.label}</strong> (backend: {inputUnitLabel(ccy, unit)}).
        </span>
      </div>

      <article className="memo-doc" aria-label="Credit Memorandum">
        <header className="memo-header">
          <div>
            <h2>Corporate Credit Assessment Memorandum</h2>
            <div>
              <strong>{company.legal_name}</strong> · {human(ca.basis.scope)} ·{' '}
              {ca.basis.standard ?? 'Accounting standard unconfirmed'} · {ccy}
            </div>
            <div style={{ fontSize: 10.5, color: '#666c68', marginTop: 2 }}>
              Period end: {dateLabel(run.period_end)} · Display unit: {unitInfo.label} (source:{' '}
              {inputUnitLabel(ccy, unit)}) · Engine: {run.engine_version}
            </div>
          </div>
          <div style={{ textAlign: 'right', fontSize: 10, color: '#666c68' }}>
            <div><strong>BankRisk</strong> · Non-autonomous review aid</div>
            <div>Run ID: {run.id.slice(0, 8)}</div>
            <div>Config: {config?.name ?? '—'} {pinnedVer != null ? `v${pinnedVer}` : ''}</div>
            <div>Generated: {dateLabel(run.created_at)}</div>
          </div>
        </header>

        <section className="memo-section">
          <h3>1. Executive Transaction Summary</h3>
          <dl className="memo-kv">
            <div><dt>Proposed Principal</dt><dd title={tip(loan?.terms.principal)}>{loan ? money(loan.terms.principal) : 'Unavailable'}</dd></div>
            <div><dt>Indicative Rate / Tenure</dt><dd>{loan ? `${formatPercentValue(loan.terms.annual_interest_rate)} / ${loan.terms.tenure_months}m` : 'Unavailable'}</dd></div>
            <div><dt>Recommendation</dt><dd>{human(rec?.status ?? 'Unavailable')}</dd></div>
            <div><dt>Aggregate Profile</dt><dd>{ca.illustrative_tier ? human(ca.illustrative_tier) : 'Incomplete'}</dd></div>
            <div><dt>Max Affordable Borrowing</dt><dd title={tip(run.max_affordable_borrowing)}>{money(run.max_affordable_borrowing)}</dd></div>
            <div><dt>RAROC / Target Rate</dt><dd>{run.raroc != null ? formatPercentValue(run.raroc) : 'Unavailable'} / {formatPercentValue(run.target_raroc_rate)}</dd></div>
          </dl>
          <p style={{ marginTop: 7 }}>
            {rec?.supporting_reasons?.length
              ? rec.supporting_reasons.join(' · ')
              : rec?.required_followup?.[0] ?? 'No recommendation summary returned by API.'}
          </p>
        </section>

        <section className="memo-section">
          <h3>2. Borrower Profile &amp; Financial Assessment</h3>
          <p>
            Aggregate status: <strong>{human(ca.aggregate_status)}</strong> · Score:{' '}
            <strong>{ca.aggregate_score != null ? formatDecimal(ca.aggregate_score, 0, 2) : 'Unavailable'}</strong> ·
            Data quality: <strong>{human(ca.data_quality.status)}</strong> · Financial risk warnings:{' '}
            <strong>{ca.financial_risk_warning_count}</strong>.
          </p>
          <table className="credit-table">
            <thead>
              <tr>
                <th>Dimension</th>
                <th className="numeric">Weight</th>
                <th>Status</th>
                <th className="numeric">Score</th>
                <th>Missing Inputs</th>
              </tr>
            </thead>
            <tbody>
              {ca.dimensions.map((d) => (
                <tr key={d.dimension}>
                  <td>{human(d.dimension)}</td>
                  <td className="numeric">{formatPercentValue(d.weight, 0)}</td>
                  <td>{human(d.status)}</td>
                  <td className="numeric">{d.score != null ? formatDecimal(d.score, 0, 2) : 'Unavailable'}</td>
                  <td>{d.missing_inputs.length ? d.missing_inputs.map(human).join(', ') : 'None'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>

        <section className="memo-section">
          <h3>3. Proposed Facility Terms</h3>
          {loan ? (
            <dl className="memo-kv">
              <div><dt>Structure</dt><dd>{human(loan.terms.structure)}</dd></div>
              <div><dt>Frequency</dt><dd>{human(loan.terms.frequency)}</dd></div>
              <div><dt>Origination</dt><dd>{dateLabel(loan.terms.origination_date)}</dd></div>
              <div><dt>Total Interest</dt><dd title={tip(loan.total_interest)}>{money(loan.total_interest)}</dd></div>
              <div><dt>Total Fees</dt><dd title={tip(loan.total_fees)}>{money(loan.total_fees)}</dd></div>
              <div><dt>Peak Debt Service</dt><dd title={tip(loan.peak_debt_service)}>{money(loan.peak_debt_service)}</dd></div>
              <div><dt>Total Repayment</dt><dd title={tip(loan.total_repayment)}>{money(loan.total_repayment)}</dd></div>
              <div><dt>Grace Periods</dt><dd>{loan.terms.grace_periods}</dd></div>
              <div><dt>Reconciliation Diff</dt><dd>{money(loan.reconciliation_diff)}</dd></div>
            </dl>
          ) : (
            <p>No proposed loan facility configured. Values remain unavailable.</p>
          )}
        </section>

        <section className="memo-section">
          <h3>4. Debt Capacity &amp; Repayment Analysis</h3>
          {ca.borrowing_capacity ? (
            <>
              <p>
                Status: <strong>{human(ca.borrowing_capacity.status)}</strong> · Binding:{' '}
                <strong>{ca.borrowing_capacity.binding_constraint ? human(ca.borrowing_capacity.binding_constraint) : 'Unavailable'}</strong> ·
                Max affordable borrowing: <strong>{money(ca.borrowing_capacity.max_affordable_borrowing)}</strong>.
              </p>
              <table className="credit-table">
                <thead>
                  <tr>
                    <th>Constraint</th>
                    <th>Scenario</th>
                    <th className="numeric">Threshold</th>
                    <th className="numeric">Limit ({unitInfo.label})</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody>
                  {ca.borrowing_capacity.constraints.map((c, idx) => (
                    <tr key={`${c.constraint}-${c.scenario}-${idx}`}>
                      <td>{human(c.constraint)}{c.uses_proxy ? ' (proxy)' : ''}</td>
                      <td>{human(c.scenario)}</td>
                      <td className="numeric">{c.threshold ?? 'Unavailable'}</td>
                      <td className="numeric" title={tip(c.limit_amount)}>{money(c.limit_amount)}</td>
                      <td>{human(c.status)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          ) : (
            <p>Borrowing-capacity assessment unavailable (missing borrowing inputs or existing debt schedule).</p>
          )}
        </section>

        <section className="memo-section">
          <h3>5. Credit Risk &amp; Collateral</h3>
          {risk && risk.status === 'computed' && risk.multi_period_ecl ? (
            <dl className="memo-kv">
              <div><dt>PD Basis</dt><dd>{human(risk.pd_basis ?? 'conditional_hazard')}</dd></div>
              <div><dt>LGD Source</dt><dd>{human(risk.lgd_source ?? 'manual')}</dd></div>
              <div><dt>Cumulative PD</dt><dd>{formatPercentValue(risk.multi_period_ecl.final_cumulative_pd)}</dd></div>
              <div><dt>Undiscounted ECL</dt><dd title={tip(risk.multi_period_ecl.total_undiscounted_el)}>{money(risk.multi_period_ecl.total_undiscounted_el, 3)}</dd></div>
              <div><dt>Discounted ECL</dt><dd title={tip(risk.multi_period_ecl.total_discounted_el)}>{money(risk.multi_period_ecl.total_discounted_el, 3)}</dd></div>
              <div><dt>Provenance</dt><dd>{human(risk.provenance ?? 'hypothetical_assumption')}</dd></div>
            </dl>
          ) : (
            <p>Credit risk / ECL unavailable: {risk?.reason ?? 'PD, LGD or collateral inputs not supplied.'}</p>
          )}
        </section>

        <section className="memo-section">
          <h3>6. Bank Profitability &amp; Indicative Pricing</h3>
          {prof ? (
            <dl className="memo-kv">
              <div><dt>Net Interest Income</dt><dd title={tip(prof.total_net_interest_income)}>{money(prof.total_net_interest_income)}</dd></div>
              <div><dt>Fee Income</dt><dd title={tip(prof.total_fee_income)}>{money(prof.total_fee_income)}</dd></div>
              <div><dt>Expected Credit Loss</dt><dd title={tip(prof.total_expected_credit_loss)}>{money(prof.total_expected_credit_loss, 3)}</dd></div>
              <div><dt>Profit ({human(prof.profit_basis)})</dt><dd title={tip(prof.total_risk_adjusted_profit)}>{money(prof.total_risk_adjusted_profit)}</dd></div>
              <div><dt>Annualized RAROC</dt><dd>{prof.raroc != null ? formatPercentValue(prof.raroc) : human(prof.raroc_status)}</dd></div>
              <div><dt>Economic Profit</dt><dd title={tip(prof.total_economic_profit)}>{money(prof.total_economic_profit)}</dd></div>
              <div><dt>Break-Even Rate</dt><dd>{formatPercentValue(pricing?.break_even_rate)}</dd></div>
              <div><dt>Target RAROC Rate</dt><dd>{formatPercentValue(pricing?.target_raroc_rate)}</dd></div>
              <div><dt>Spread vs Target</dt><dd>{formatBpsDiff(pricing?.spread_vs_target_raroc)}</dd></div>
            </dl>
          ) : (
            <p>Bank profitability and indicative pricing unavailable (missing facility, PD/LGD or bank economics).</p>
          )}
        </section>

        <section className="memo-section">
          <h3>7. Scenario &amp; Covenant Assessment</h3>
          {aff ? (
            <>
              <p>
                Affordability status: <strong>{human(aff.status)}</strong>
                {aff.uncovered_loan_years.length > 0
                  ? ` · Uncovered loan years beyond forecast horizon: Y${aff.uncovered_loan_years.join(', Y')}`
                  : ''}
                .
              </p>
              {aff.years.length > 0 ? (
                <table className="credit-table">
                  <thead>
                    <tr>
                      <th>Scenario</th>
                      <th>Period End</th>
                      <th className="numeric">Combined DS</th>
                      <th className="numeric">DSCR</th>
                      <th>Breaches</th>
                    </tr>
                  </thead>
                  <tbody>
                    {aff.years.map((y, i) => (
                      <tr key={`${y.scenario_name}-${y.end}-${i}`}>
                        <td>{y.scenario_name}</td>
                        <td>{dateLabel(y.end)}</td>
                        <td className="numeric">{money(y.combined_debt_service)}</td>
                        <td className="numeric">{y.dscr != null ? `${formatDecimal(y.dscr, 0, 2)}×` : 'Unavailable'}</td>
                        <td>{y.covenant_breaches.length ? y.covenant_breaches.map(human).join(', ') : 'None'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              ) : (
                <p>No scenario affordability rows computed (missing forecast scenarios or existing debt schedule).</p>
              )}
            </>
          ) : (
            <p>Affordability assessment unavailable.</p>
          )}
        </section>

        <section className="memo-section">
          <h3>8. Key Risks &amp; Potential Mitigations</h3>
          <ul className="credit-list">
            {(rec?.failed_affordability_conditions ?? []).map((item) => (
              <li key={`aff-${item}`}>Affordability / covenant issue: {human(item)}.</li>
            ))}
            {(rec?.pricing_shortfalls ?? []).map((item) => (
              <li key={`pr-${item}`}>Pricing shortfall: {human(item)}.</li>
            ))}
            {(rec?.binding_constraints ?? []).map((item) => (
              <li key={`bc-${item}`}>Binding constraint: {human(item)}.</li>
            ))}
            {(rec?.potential_mitigations ?? []).map((item) => (
              <li key={`mit-${item}`}>Potential mitigation: {item}.</li>
            ))}
            {ca.data_quality.lease_accounting_provisional && (
              <li>Provisional Ind AS 116 lease accounting: ROU depreciation and lease-principal outflows remain unscheduled.</li>
            )}
            {!(
              (rec?.failed_affordability_conditions ?? []).length ||
              (rec?.pricing_shortfalls ?? []).length ||
              (rec?.binding_constraints ?? []).length ||
              (rec?.potential_mitigations ?? []).length
            ) && (
              <li>No engine-flagged risks beyond standard underwriting review and disclosures.</li>
            )}
          </ul>
        </section>

        <section className="memo-section">
          <h3>9. Outstanding Information Requirements</h3>
          {(rec?.material_missing_inputs ?? []).length > 0 ? (
            <ul className="credit-list">
              {rec!.material_missing_inputs.map((m) => (
                <li key={m}>{human(m)}</li>
              ))}
            </ul>
          ) : (
            <p>No material missing inputs flagged for this run.</p>
          )}
        </section>

        <section className="memo-section">
          <h3>10. Credit Recommendation &amp; Methodology Disclosures</h3>
          <p>
            <strong>Status:</strong> {human(rec?.status ?? 'Unavailable')} ·{' '}
            <strong>Autonomous Approval:</strong> {rec?.is_autonomous_approval ? 'Yes' : 'No (human committee review required)'}.
          </p>
          {(rec?.required_followup ?? []).length > 0 && (
            <ul className="credit-list">
              {rec!.required_followup.map((p) => (
                <li key={p}>{p}</li>
              ))}
            </ul>
          )}
          <ul className="credit-list" style={{ marginTop: 6 }}>
            {run.disclosures.map((d, i) => (
              <li key={i}>{d}</li>
            ))}
          </ul>
        </section>

        <section className="memo-section">
          <h3>11. Source References &amp; Lineage Identifiers</h3>
          <dl className="memo-kv">
            <div><dt>Credit Run ID</dt><dd><code>{run.id}</code></dd></div>
            <div><dt>Input SHA-256</dt><dd><code>{run.input_sha256.slice(0, 16)}…</code></dd></div>
            <div><dt>Config ID / Version</dt><dd><code>{run.evidence.config_id?.slice(0, 8) ?? '—'}</code> v{pinnedVer ?? '—'}</dd></div>
            <div><dt>Config SHA-256</dt><dd><code>{run.evidence.config_sha256?.slice(0, 16)}…</code></dd></div>
            <div><dt>Forecast Run ID</dt><dd><code>{run.evidence.forecast_run_id?.slice(0, 8) ?? 'None'}</code></dd></div>
            <div><dt>Analysis Run ID</dt><dd><code>{run.evidence.analysis_run_id?.slice(0, 8) ?? 'None'}</code></dd></div>
          </dl>
        </section>
      </article>
    </div>
  );
}
