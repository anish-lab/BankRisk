import { useState } from 'react';
import { dateLabel, human } from './format';
import type {
  CandidateFeasibility,
  ExposureGroup,
  ExposureMeasure,
  Frontier,
  MetricChange,
  MonetaryBasis,
  OptimizationCandidate,
  OptimizationResult,
  PortfolioResult,
  PortfolioSlice,
  ScenarioRank,
  ScenarioResult,
} from './portfolio-api';
import {
  CANDIDATE_LABELS,
  candidateReview,
  clampBarPercent,
  formatCategory,
  isFrontierOrdinal,
  lossStatusSummary,
  optimizationPlotPoints,
  percentagePoints,
  portfolioEffectiveCount,
  portfolioHhi,
  portfolioMoney,
  portfolioPercent,
  portfolioRatio,
  portfolioUnitLabel,
  rankStatusLabel,
  securityExposure,
} from './portfolio-format';

function sliceOf(result: PortfolioResult | PortfolioSlice | null | undefined): PortfolioSlice | null {
  if (!result) return null;
  if ('exposure' in result && 'concentration' in result) return result;
  return result.pro_forma ?? result.converted[0] ?? result.native[0] ?? null;
}

function exposureValue(exposure: ExposureGroup['exposure'], measure: ExposureMeasure): string | null {
  if (measure === 'ead') return exposure.ead;
  return exposure[measure];
}

function borrowerBasis(scenario: ScenarioResult, borrowerId: string): MonetaryBasis | null {
  const basis = scenario.borrowers.find((borrower) => borrower.borrower_id === borrowerId)?.forecast?.basis;
  return basis && typeof basis === 'object' && !Array.isArray(basis) && typeof basis.currency === 'string'
    ? { currency: basis.currency, scale: 'units' }
    : null;
}

function pillTone(status: string): 'ok' | 'warn' | 'bad' | 'muted' {
  const s = status.toLowerCase();
  if (['pass', 'passed', 'within_limit', 'feasible', 'complete', 'ok', 'clear', 'resolved'].includes(s)) return 'ok';
  if (['breach', 'breached', 'fail', 'failed', 'infeasible', 'newly_breached', 'worsened', 'critical'].includes(s)) return 'bad';
  if (['incomplete', 'warning', 'provisional', 'review_required', 'partial'].includes(s)) return 'warn';
  return 'muted';
}

function ExposureBars({
  groups,
  basis,
  measure = 'ead',
  shareMeasure,
  breachCategories,
  emptyLabel = 'No breakdown data available.',
}: {
  groups: ExposureGroup[] | undefined;
  basis: MonetaryBasis;
  measure?: ExposureMeasure;
  shareMeasure?: ExposureMeasure;
  breachCategories?: Set<string>;
  emptyLabel?: string;
}) {
  if (!groups?.length) return <p className="pf-note">{emptyLabel}</p>;
  const sorted = [...groups].sort((a, b) => {
    const av = Number(exposureValue(a.exposure, measure) ?? -1);
    const bv = Number(exposureValue(b.exposure, measure) ?? -1);
    return bv - av;
  });
  return (
    <div className="pf-bars">
      {sorted.map((group) => {
        const label = formatCategory(group.category);
        const isUnknown = group.category == null || group.category.trim() === '';
        const val = exposureValue(group.exposure, measure);
        const share = measure === shareMeasure ? group.share : null;
        const breached = group.category != null && breachCategories?.has(group.category);
        return (
          <div className="pf-bar-row" key={`${label}:${group.facility_ids.join(',')}`}>
            <span className={`pf-bar-label ${isUnknown ? 'is-unknown' : ''}`} title={`${label} (${group.facility_ids.length} facilities)`}>
              {label}
            </span>
            <div className="pf-bar-track" aria-hidden="true">
              <div
                className={`pf-bar-fill ${breached ? 'is-breach' : isUnknown ? 'is-warn' : ''}`}
                style={{ width: `${clampBarPercent(share)}%` }}
              />
            </div>
            <span className="pf-bar-val">
              {portfolioMoney(val, basis)}
              <small>{share != null ? portfolioPercent(share, 1) : '—'}</small>
            </span>
          </div>
        );
      })}
    </div>
  );
}

export function PortfolioOverviewView({
  result,
  onSelectFacility,
}: {
  result: PortfolioResult | PortfolioSlice;
  onSelectFacility: (facilityId: string) => void;
}) {
  const slice = sliceOf(result);
  if (!slice) return <p className="pf-note">No portfolio exposure slice is available for this run.</p>;
  const basis = slice.money;
  const loss = lossStatusSummary(slice.risk, basis);
  const valuationDate = 'valuation_date' in result ? result.valuation_date : null;
  const breaches = slice.policies.filter((p) => ['breach', 'breached', 'fail', 'failed'].includes(p.status.toLowerCase()));
  const incompletePolicies = slice.policies.filter((p) => p.status.toLowerCase() === 'incomplete');
  const breachBorrowers = new Set(breaches.filter((b) => b.limit.target === 'borrower' && b.category).map((b) => b.category!));
  const breachSectors = new Set(breaches.filter((b) => b.limit.target === 'sector' && b.category).map((b) => b.category!));
  const shareMeasure = 'concentration_measure' in result ? result.concentration_measure : undefined;
  const classifications = 'native' in result ? result.native : [slice];

  const priorities: { tone: 'bad' | 'warn'; title: string; detail: string }[] = [];
  for (const b of breaches) {
    priorities.push({
      tone: 'bad',
      title: `Policy breach: ${b.limit.limit_id}`,
      detail: `${human(b.limit.target)}${b.category ? ` (${b.category})` : ''} · Actual ${
        b.limit.measure !== 'amount' ? portfolioPercent(b.actual, 1) : portfolioMoney(b.actual, basis)
      } vs limit ${
        b.limit.measure !== 'amount' ? portfolioPercent(b.limit.threshold, 1) : portfolioMoney(b.limit.threshold, basis)
      }`,
    });
  }
  if (!loss.complete) {
    priorities.push({
      tone: 'warn',
      title: 'Incomplete credit-loss coverage',
      detail: loss.detail,
    });
  }
  for (const p of incompletePolicies) {
    priorities.push({
      tone: 'warn',
      title: `Incomplete limit: ${p.limit.limit_id}`,
      detail: p.reason ?? `${human(p.limit.target)} could not be evaluated due to missing evidence.`,
    });
  }
  if (slice.profitability.missing_facility_ids.length) priorities.push({
    tone: 'warn', title: 'Missing pricing evidence',
    detail: slice.profitability.missing_facility_ids.join(', '),
  });
  const undated = slice.maturity.groups.find((group) => group.category == null);
  if (undated?.facility_ids.length) priorities.push({
    tone: 'warn', title: 'Missing maturity dates', detail: undated.facility_ids.join(', '),
  });
  if (Number(slice.maturity.schedule_missing_outstanding) > 0) priorities.push({
    tone: 'warn', title: 'Missing repayment schedules',
    detail: `${portfolioMoney(slice.maturity.schedule_missing_outstanding, basis)} outstanding`,
  });

  return (
    <div style={{ display: 'grid', gap: 14 }}>
      <div className="pf-ledger-strip" aria-label="Portfolio key metrics">
        <div>
          <span>Committed capital</span>
          <strong>{portfolioMoney(slice.exposure.committed, basis)}</strong>
          <small>{portfolioUnitLabel(basis)} · {slice.facilities.length} facilities</small>
        </div>
        <div>
          <span>Outstanding principal</span>
          <strong>{portfolioMoney(slice.exposure.outstanding, basis)}</strong>
          <small>{valuationDate ? `As of ${dateLabel(valuationDate)}` : 'Current slice'}</small>
        </div>
        <div>
          <span>Undrawn commitments</span>
          <strong>{portfolioMoney(slice.exposure.undrawn, basis)}</strong>
          <small>Off-balance commitment</small>
        </div>
        <div>
          <span>Exposure at default (EAD)</span>
          <strong>{portfolioMoney(slice.exposure.ead, basis)}</strong>
          <small>
            {Number(slice.exposure.missing_ead_committed) > 0
              ? `Known ${portfolioMoney(slice.exposure.known_ead, basis)} (${portfolioMoney(slice.exposure.missing_ead_committed, basis)} missing)`
              : 'Complete EAD basis'}
          </small>
        </div>
        <div>
          <span>Expected loss (EL)</span>
          <strong>{loss.headline}</strong>
          <small>
            <span className={`pf-pill ${loss.complete ? 'ok' : 'warn'}`}>{loss.badge}</span>
          </small>
        </div>
        <div>
          <span>Expected-loss coverage</span>
          <strong>{portfolioPercent(slice.risk.coverage, 1)}</strong>
          <small>
            {slice.risk.known_loss != null && !loss.complete
              ? `Known EL ${portfolioMoney(slice.risk.known_loss, basis)}`
              : `EL / EAD ${portfolioPercent(slice.risk.loss_to_ead, 2)}`}
          </small>
        </div>
        <div>
          <span>Annualized RAROC</span>
          <strong>{portfolioPercent(slice.profitability.raroc, 2)}</strong>
          <small>
            {slice.profitability.profit_basis
              ? `${human(slice.profitability.profit_basis)} basis`
              : slice.profitability.missing_facility_ids.length
                ? `${slice.profitability.missing_facility_ids.length} missing pricing`
                : 'Unsupported basis'}
          </small>
        </div>
      </div>

      {!loss.complete && (
        <div className="pf-banner pf-banner-warn" role="status">
          <strong>Partial expected loss only:</strong>
          <span>
            Complete portfolio expected loss is <strong>Unavailable</strong>. {loss.detail} Missing values are never treated as zero.
          </span>
        </div>
      )}

      <div className="pf-grid-2">
        <section className="pf-section">
          <div className="pf-section-head">
            <h3>Borrower exposure (EAD)</h3>
            <small>
              HHI {portfolioHhi(slice.concentration.hhi_0_to_1)} · Eff. count {portfolioEffectiveCount(slice.concentration.effective_borrower_count)}
            </small>
          </div>
          <ExposureBars groups={slice.groups.borrower} basis={basis} shareMeasure={shareMeasure} breachCategories={breachBorrowers} />
          <div className="pf-section-head" style={{ marginTop: 8 }}>
            <h3>Sector exposure (EAD)</h3>
            <small>{portfolioUnitLabel(basis)}</small>
          </div>
          <ExposureBars groups={slice.groups.sector} basis={basis} shareMeasure={shareMeasure} breachCategories={breachSectors} />
        </section>

        <section className="pf-section">
          <div className="pf-section-head">
            <h3>Review priorities &amp; policy breaches</h3>
            <small>
              {slice.policies.length ? `${breaches.length} breached · ${incompletePolicies.length} incomplete` : 'No policy limits configured'}
            </small>
          </div>
          {priorities.length === 0 ? (
            <p className="pf-note">No additional findings from the checks performed. Expected-loss coverage measures credit evidence only.</p>
          ) : (
            <div className="pf-table-wrap">
              <table className="pf-table">
                <thead>
                  <tr>
                    <th>Status</th>
                    <th>Finding</th>
                  </tr>
                </thead>
                <tbody>
                  {priorities.map((item, idx) => (
                    <tr key={`${item.title}:${idx}`}>
                      <td><span className={`pf-pill ${item.tone}`}>{item.tone === 'bad' ? 'Breach' : 'Review'}</span></td>
                      <td>
                        <strong>{item.title}</strong>
                        <small>{item.detail}</small>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <div className="pf-section-head" style={{ marginTop: 8 }}>
            <h3>Exposure classification</h3>
            <small>Backend totals by native monetary basis</small>
          </div>
          <div className="pf-table-wrap">
            <table className="pf-table">
              <thead>
                <tr>
                  <th>Classification</th>
                  <th className="num">Facilities</th>
                  <th className="num">Committed</th>
                  <th className="num">Outstanding</th>
                  <th className="num">EAD</th>
                </tr>
              </thead>
              <tbody>
                {classifications.map((row) => (
                  <tr key={`${row.kind}:${row.money.currency}:${row.money.scale}`}>
                    <td>{human(row.kind)}</td>
                    <td className="num">{row.facilities.length}</td>
                    <td className="num">{portfolioMoney(row.exposure.committed, row.money)}</td>
                    <td className="num">{portfolioMoney(row.exposure.outstanding, row.money)}</td>
                    <td className="num">{portfolioMoney(row.exposure.ead, row.money)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      </div>

      <section className="pf-section">
        <div className="pf-section-head">
          <h3>Facility summary</h3>
          <small>Select a facility for exact risk, collateral &amp; pricing evidence</small>
        </div>
        <div className="pf-table-wrap">
          <table className="pf-table">
            <thead>
              <tr>
                <th>Facility</th>
                <th>Borrower / Sector</th>
                <th>Kind</th>
                <th className="num">Committed</th>
                <th className="num">Outstanding</th>
                <th className="num">EAD</th>
                <th className="num">PD</th>
                <th className="num">LGD</th>
                <th className="num">Expected loss</th>
                <th>Evidence</th>
              </tr>
            </thead>
            <tbody>
              {slice.facilities.map((row) => (
                <tr key={row.facility.facility_id}>
                  <td>
                    <button type="button" className="pf-link" onClick={() => onSelectFacility(row.facility.facility_id)}>
                      {row.facility.facility_id}
                    </button>
                    {row.facility.maturity && <small>Mat. {dateLabel(row.facility.maturity)}</small>}
                  </td>
                  <td>
                    {row.facility.borrower_id}
                    <small>{formatCategory(row.facility.sector)} · {formatCategory(row.facility.geography)}</small>
                  </td>
                  <td><span className="pf-pill muted">{human(row.facility.kind)}</span></td>
                  <td className="num">{portfolioMoney(row.exposure.committed, basis)}</td>
                  <td className="num">{portfolioMoney(row.exposure.outstanding, basis)}</td>
                  <td className="num">{portfolioMoney(row.exposure.ead, basis)}</td>
                  <td className="num">{portfolioPercent(row.pd, 2)}</td>
                  <td className="num">{portfolioPercent(row.lgd, 2)}</td>
                  <td className="num">{portfolioMoney(row.expected_loss, basis)}</td>
                  <td>
                    {row.missing.length ? (
                      <span className="pf-pill warn" title={row.missing.join(', ')}>Missing ({row.missing.length})</span>
                    ) : (
                      <span className="pf-pill ok">Complete</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}

export function PortfolioConcentrationView({ result }: { result: PortfolioResult | PortfolioSlice }) {
  const [measure, setMeasure] = useState<ExposureMeasure>('ead');
  const slice = sliceOf(result);
  if (!slice) return <p className="pf-note">No concentration slice available.</p>;
  const basis = slice.money;
  const mat = slice.maturity;
  const security = securityExposure(slice);
  const shareMeasure = 'concentration_measure' in result ? result.concentration_measure : undefined;

  return (
    <div style={{ display: 'grid', gap: 14 }}>
      <div className="pf-section-head">
        <h2>Concentration &amp; maturity analysis</h2>
        <div className="pf-subtabs" role="tablist" aria-label="Exposure measure">
          {(['ead', 'outstanding', 'committed'] as const).map((m) => (
            <button
              key={m}
              type="button"
              className={measure === m ? 'is-active' : undefined}
              onClick={() => setMeasure(m)}
            >
              {m === 'ead' ? 'EAD' : human(m)}
            </button>
          ))}
        </div>
      </div>

      <div className="pf-ledger-strip">
        <div>
          <span>Top-N borrower share</span>
          <strong>{portfolioPercent(slice.concentration.top_n_share, 2)}</strong>
          <small>{slice.concentration.top_n_borrowers.join(', ') || 'Unavailable'}</small>
        </div>
        <div>
          <span>HHI (0–1 scale)</span>
          <strong>{portfolioHhi(slice.concentration.hhi_0_to_1, '0_to_1')}</strong>
          <small>Standardized concentration</small>
        </div>
        <div>
          <span>HHI (0–10,000 scale)</span>
          <strong>{portfolioHhi(slice.concentration.hhi_0_to_10000, '0_to_10000')}</strong>
          <small>Basis-point squared sum</small>
        </div>
        <div>
          <span>Effective borrower count</span>
          <strong>{portfolioEffectiveCount(slice.concentration.effective_borrower_count)}</strong>
          <small>1 / HHI equivalent names</small>
        </div>
        <div>
          <span>Collateral coverage</span>
          <strong>{portfolioPercent(slice.collateral_coverage, 1)}</strong>
          <small>Secured EAD {portfolioMoney(security.secured, basis)}</small>
          <small>EAD with recovery assessment {portfolioMoney(slice.collateral_covered_ead, basis)}</small>
          {security.hasUnclassified && <small>Unclassified EAD {portfolioMoney(security.unclassified, basis)}</small>}
        </div>
        <div>
          <span>Bullet share</span>
          <strong>{portfolioPercent(mat.bullet_share, 1)}</strong>
          <small>{portfolioMoney(mat.bullet_outstanding, basis)} bullet outst.</small>
        </div>
      </div>

      <div className="pf-grid-2">
        <section className="pf-section">
          <h3>Borrower concentration ({measure === 'ead' ? 'EAD' : human(measure)})</h3>
          <ExposureBars groups={slice.groups.borrower} basis={basis} measure={measure} shareMeasure={shareMeasure} />
          <h3 style={{ marginTop: 10 }}>Corporate-group concentration</h3>
          <ExposureBars groups={slice.groups.group} basis={basis} measure={measure} shareMeasure={shareMeasure} />
          <h3 style={{ marginTop: 10 }}>Security classification</h3>
          <ExposureBars groups={slice.groups.security} basis={basis} measure={measure} shareMeasure={shareMeasure} />
        </section>

        <section className="pf-section">
          <h3>Sector concentration ({measure === 'ead' ? 'EAD' : human(measure)})</h3>
          <ExposureBars groups={slice.groups.sector} basis={basis} measure={measure} shareMeasure={shareMeasure} />
          <h3 style={{ marginTop: 10 }}>Geographic concentration</h3>
          <ExposureBars groups={slice.groups.geography} basis={basis} measure={measure} shareMeasure={shareMeasure} />
          <h3 style={{ marginTop: 10 }}>Maturity buckets (outstanding)</h3>
          <ExposureBars groups={mat.groups} basis={basis} measure="outstanding" shareMeasure="outstanding" />
        </section>
      </div>

      <section className="pf-section">
        <div className="pf-section-head">
          <h3>Policy thresholds &amp; headroom</h3>
          <small>Headroom is expressed in each policy&apos;s declared measure</small>
        </div>
        {slice.policies.length === 0 ? (
          <p className="pf-note">No policy limits configured for this portfolio version.</p>
        ) : (
          <div className="pf-table-wrap">
            <table className="pf-table">
              <thead>
                <tr>
                  <th>Limit</th>
                  <th>Target</th>
                  <th>Category</th>
                  <th className="num">Threshold</th>
                  <th className="num">Actual</th>
                  <th className="num">Headroom</th>
                  <th className="num">Affected EAD</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {slice.policies.map((p) => {
                  const fmt = (v: string | null) =>
                    p.limit.measure === 'share' || p.limit.measure === 'rate'
                      ? portfolioPercent(v, 2)
                      : portfolioMoney(v, p.limit.money ?? basis);
                  return (
                    <tr key={`${p.limit.limit_id}:${p.category ?? 'all'}`}>
                      <td>
                        <strong>{p.limit.limit_id}</strong>
                        <small>{p.limit.provenance}</small>
                      </td>
                      <td>{human(p.limit.target)}</td>
                      <td>{formatCategory(p.category)}</td>
                      <td className="num">{fmt(p.limit.threshold)}</td>
                      <td className="num">{fmt(p.actual)}</td>
                      <td className="num">{fmt(p.headroom)}</td>
                      <td className="num">{portfolioMoney(p.affected_exposure, basis)}</td>
                      <td>
                        <span className={`pf-pill ${pillTone(p.status)}`}>{human(p.status)}</span>
                        {p.reason && <small>{p.reason}</small>}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {mat.scheduled_repayments.length > 0 && (
        <section className="pf-section">
          <div className="pf-section-head">
            <h3>Scheduled repayments</h3>
            <small>
              {mat.scheduled_repayments.length} cash flows · Missing schedule outst.: {portfolioMoney(mat.schedule_missing_outstanding, basis)}
            </small>
          </div>
          <div className="pf-table-wrap">
            <table className="pf-table">
              <thead>
                <tr>
                  <th>Date</th>
                  <th>Facility</th>
                  <th className="num">Principal</th>
                  <th className="num">Interest</th>
                </tr>
              </thead>
              <tbody>
                {mat.scheduled_repayments.slice(0, 40).map((r, i) => (
                  <tr key={`${r.facility_id}:${r.date}:${i}`}>
                    <td>{dateLabel(r.date)}</td>
                    <td>{r.facility_id}</td>
                    <td className="num">{portfolioMoney(r.principal, basis)}</td>
                    <td className="num">{portfolioMoney(r.interest, basis)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}

function StressImpact({ scenario, slice }: { scenario: ScenarioResult; slice: PortfolioSlice | null }) {
  const comparison = scenario.comparisons.find(({ key }) => key.kind === slice?.kind &&
    key.basis.currency === slice.money.currency && key.basis.scale === slice.money.scale && key.converted === slice.converted);
  const breached = scenario.borrower_comparisons.flatMap((row) => row.covenants
    .filter(({ stressed }) => stressed.status === 'breached')
    .map(({ stressed }) => ({ row, metric: stressed.metric })));
  const borrower = breached[0]?.row ?? scenario.borrower_comparisons[0];
  const forecastBasis = borrower ? borrowerBasis(scenario, borrower.borrower_id) : null;
  const impact = (label: string, change: MetricChange | undefined, fmt: (value: string | null) => string) => (
    <div>
      <span>{label}</span>
      <strong title={change ? `${change.baseline ?? 'Unavailable'} → ${change.stressed ?? 'Unavailable'}` : undefined}>
        {change ? `${fmt(change.baseline)} → ${fmt(change.stressed)}` : 'Unavailable'}
      </strong>
    </div>
  );
  return (
    <section className="pf-section pf-impact" aria-label="Scenario impact">
      <div className="pf-section-head">
        <h3>{scenario.scenario.name} · impact</h3>
        <small>{borrower ? `${borrower.borrower_id} · FY ending ${dateLabel(borrower.end)}` : 'No linked borrower forecast'}</small>
      </div>
      <div className="pf-impact-metrics">
        {impact('Complete expected loss', comparison?.metrics.expected_loss, (value) => portfolioMoney(value, slice?.money))}
        {impact('DSCR', borrower?.metrics.dscr, portfolioRatio)}
        {impact('Operating profit', borrower?.metrics.operating_profit, (value) => portfolioMoney(value, forecastBasis))}
        {impact('Closing cash', borrower?.metrics.closing_cash, (value) => portfolioMoney(value, forecastBasis))}
        {impact('Cash shortfall', borrower?.metrics.cash_shortfall, (value) => portfolioMoney(value, forecastBasis))}
      </div>
      {breached.length > 0 ? (
        <p className="pf-note pf-breached"><strong>Covenant breaches</strong> {breached.map(({ row, metric }) =>
          `${row.borrower_id} · ${dateLabel(row.end)} · ${human(metric ?? 'Covenant')}`).join(' / ')}</p>
      ) : (
        <p className="pf-note">{scenario.borrower_comparisons.some((row) => row.covenants.some((cov) => cov.stressed.status === 'satisfied'))
          ? 'No evaluated covenant breaches.' : 'No conclusive borrower covenant results.'}</p>
      )}
    </section>
  );
}

export function PortfolioStressView({
  baseline,
  scenarios,
  rankings,
  basis,
}: {
  baseline: ScenarioResult | null;
  scenarios: ScenarioResult[];
  rankings: ScenarioRank[];
  basis: MonetaryBasis;
}) {
  const [selectedName, setSelectedName] = useState(scenarios[0]?.scenario.name ?? '');
  const active = scenarios.find((s) => s.scenario.name === selectedName) ?? scenarios[0];
  const baseSlice = sliceOf(baseline?.portfolio);
  const ranking = rankings[0];

  if (!scenarios.length) {
    return <p className="pf-note">No stress scenarios were included in this run. Submit a stress testing run from the toolbar above.</p>;
  }

  return (
    <div style={{ display: 'grid', gap: 14 }}>
      <div className="pf-section-head">
        <h2>Stress scenario comparison</h2>
        <small>Baseline inputs remain immutable. Incomplete scenarios are excluded from ranking.</small>
      </div>

      {active && <StressImpact scenario={active} slice={sliceOf(active.portfolio) ?? baseSlice} />}

      <div className="pf-table-wrap">
        <table className="pf-table">
          <thead>
            <tr>
              <th>Scenario</th>
              <th>Status</th>
              <th>Transmission</th>
              <th className="num">EAD</th>
              <th className="num">Complete EL</th>
              <th className="num">Known EL</th>
              <th className="num">Coverage</th>
              <th className="num">RAROC</th>
              <th className="num">Rank</th>
            </tr>
          </thead>
          <tbody>
            {baseline && baseSlice && (
              <tr>
                <td><strong>Baseline</strong><small>Unshocked reference</small></td>
                <td><span className={`pf-pill ${pillTone(baseline.status)}`}>{human(baseline.status)}</span></td>
                <td><span className="pf-pill muted">Reference</span></td>
                <td className="num">{portfolioMoney(baseSlice.exposure.ead, basis)}</td>
                <td className="num">{portfolioMoney(baseSlice.risk.expected_loss, basis)}</td>
                <td className="num">{portfolioMoney(baseSlice.risk.known_loss, basis)}</td>
                <td className="num">{portfolioPercent(baseSlice.risk.coverage, 1)}</td>
                <td className="num">{portfolioPercent(baseSlice.profitability.raroc, 2)}</td>
                <td className="num">—</td>
              </tr>
            )}
            {scenarios.map((sc) => {
              const sSlice = sliceOf(sc.portfolio);
              const hasForecast = sc.borrowers.some((b) => b.methodology === 'forecast_backed');
              const rankInfo = ranking ? rankStatusLabel(ranking, sc.scenario.name) : null;
              return (
                <tr
                  key={sc.scenario.name}
                  className={active?.scenario.name === sc.scenario.name ? 'is-selected' : undefined}
                >
                  <td>
                    <button type="button" className="pf-link" onClick={() => setSelectedName(sc.scenario.name)}>
                      {sc.scenario.name}
                    </button>
                    <small>{human(sc.scenario.kind)}</small>
                  </td>
                  <td><span className={`pf-pill ${pillTone(sc.status)}`}>{human(sc.status)}</span></td>
                  <td>
                    <span className={`pf-pill ${hasForecast ? 'ok' : 'muted'}`}>
                      {hasForecast ? 'Forecast-backed' : 'Direct credit'}
                    </span>
                  </td>
                  <td className="num">{portfolioMoney(sSlice?.exposure.ead, basis)}</td>
                  <td className="num">{portfolioMoney(sSlice?.risk.expected_loss, basis)}</td>
                  <td className="num">{portfolioMoney(sSlice?.risk.known_loss, basis)}</td>
                  <td className="num">{portfolioPercent(sSlice?.risk.coverage, 1)}</td>
                  <td className="num">{portfolioPercent(sSlice?.profitability.raroc, 2)}</td>
                  <td className="num">
                    {rankInfo?.rank != null ? `#${rankInfo.rank}` : rankInfo?.excluded ? 'Excluded' : '—'}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      {active && (
        <div className="pf-grid-2">
          <section className="pf-section">
            <div className="pf-section-head">
              <h3>{active.scenario.name} — shock &amp; loss detail</h3>
              <span className={`pf-pill ${pillTone(active.status)}`}>{human(active.status)}</span>
            </div>
            <p className="pf-note">{active.scenario.methodology}</p>
            {active.comparisons.map((cmp, idx) => (
              <div key={idx} style={{ display: 'grid', gap: 6 }}>
                <h4>Metric deltas ({human(cmp.key.kind)})</h4>
                <div className="pf-table-wrap">
                  <table className="pf-table">
                    <thead>
                      <tr>
                        <th>Metric</th>
                        <th className="num">Baseline</th>
                        <th className="num">Stressed</th>
                        <th className="num">Abs. Δ</th>
                        <th className="num">Rel. Δ</th>
                      </tr>
                    </thead>
                    <tbody>
                      {Object.entries(cmp.metrics).map(([name, chg]) => {
                        const isPct = ['raroc', 'coverage', 'credit_coverage', 'loss_to_ead', 'utilization', 'top_n_borrower_share'].includes(name);
                        const isHhi = name.toLowerCase().includes('hhi');
                        const fmt = (v: string | null) =>
                          isPct ? portfolioPercent(v, 2) : isHhi ? portfolioHhi(v, '0_to_1') : portfolioMoney(v, cmp.key.basis);
                        const label = isHhi ? name.replaceAll('_', ' ').replace(/\bhhi\b/gi, 'HHI').replace(/^./, (c) => c.toUpperCase()) : human(name);
                        return (
                          <tr key={name}>
                            <td>{label}</td>
                            <td className="num">{fmt(chg.baseline)}</td>
                            <td className="num">{fmt(chg.stressed)}</td>
                            <td className="num">{isPct ? percentagePoints(chg.absolute) : fmt(chg.absolute)}</td>
                            <td className="num">{portfolioPercent(chg.relative, 1)}</td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>

                {cmp.losses.sector?.length > 0 && (
                  <>
                    <h4>Sector loss contributions</h4>
                    <div className="pf-table-wrap">
                      <table className="pf-table">
                        <thead>
                          <tr>
                            <th>Sector</th>
                            <th className="num">Base EL</th>
                            <th className="num">Stressed EL</th>
                            <th className="num">Δ Known EL</th>
                          </tr>
                        </thead>
                        <tbody>
                          {cmp.losses.sector.map((l) => (
                            <tr key={formatCategory(l.category)}>
                              <td>{formatCategory(l.category)}</td>
                              <td className="num">{portfolioMoney(l.baseline.expected_loss ?? l.baseline.known_loss, basis)}</td>
                              <td className="num">{portfolioMoney(l.stressed.expected_loss ?? l.stressed.known_loss, basis)}</td>
                              <td className="num">{portfolioMoney(l.comparable_known_loss.absolute, basis)}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </>
                )}
              </div>
            ))}
          </section>

          <section className="pf-section">
            <div className="pf-section-head">
              <h3>Borrower transmission &amp; covenants</h3>
              <small>{active.borrowers.length} borrower evaluations</small>
            </div>
            {active.borrower_comparisons.length === 0 ? (
              <p className="pf-note">Direct credit shock only — no linked forecast financial statements attached for this scenario.</p>
            ) : (
              active.borrower_comparisons.map((bc) => (
                <div key={`${bc.borrower_id}:${bc.end}`} className="pf-facility-card">
                  <div className="pf-section-head">
                    <strong>{bc.borrower_id} · {dateLabel(bc.end)}</strong>
                    <span className="pf-pill ok">Forecast-backed</span>
                  </div>
                  <div className="pf-table-wrap">
                    <table className="pf-table">
                      <thead>
                        <tr>
                          <th>Metric</th>
                          <th className="num">Baseline</th>
                          <th className="num">Stressed</th>
                          <th className="num">Δ</th>
                        </tr>
                      </thead>
                      <tbody>
                        {Object.entries(bc.metrics).map(([metric, chg]) => {
                          const isRatio = ['dscr', 'interest_coverage', 'leverage'].includes(metric);
                          const fmt = (v: string | null) => (isRatio ? portfolioRatio(v, 2) : portfolioMoney(v, borrowerBasis(active, bc.borrower_id)));
                          return (
                            <tr key={metric}>
                              <td>{human(metric)}</td>
                              <td className="num">{fmt(chg.baseline)}</td>
                              <td className="num">{fmt(chg.stressed)}</td>
                              <td className="num">{fmt(chg.absolute)}</td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                  {bc.covenants.length > 0 && (
                    <div className="pf-table-wrap">
                      <table className="pf-table">
                        <thead>
                          <tr>
                            <th>Covenant</th>
                            <th>Base</th>
                            <th>Stressed</th>
                            <th>Outcome</th>
                          </tr>
                        </thead>
                        <tbody>
                          {bc.covenants.map((cov, idx) => (
                            <tr key={idx}>
                              <td>{human(cov.baseline.name ?? cov.baseline.metric ?? `Covenant ${idx + 1}`)}</td>
                              <td>{human(cov.baseline.status)}</td>
                              <td>{human(cov.stressed.status)}</td>
                              <td><span className={`pf-pill ${pillTone(cov.outcome)}`}>{human(cov.outcome)}</span></td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>
              ))
            )}
            {active.issues.length > 0 && (
              <div className="pf-banner pf-banner-warn">
                <strong>Issues:</strong> {active.issues.join(' · ')}
              </div>
            )}
          </section>
        </div>
      )}
    </div>
  );
}

function RiskReturnPlot({
  candidates, frontiers, result, basis, total, page, compareIds, onCompare,
}: {
  candidates: OptimizationCandidate[];
  frontiers: Frontier[];
  result: OptimizationResult;
  basis: MonetaryBasis;
  total: number;
  page: number;
  compareIds: number[];
  onCompare: (ordinal: number) => void;
}) {
  const points = optimizationPlotPoints(candidates);
  const selected = new Set(frontiers.flatMap((frontier) => frontier.selections.map((selection) => selection.candidate_ordinal)));
  const portfolio = result.request.portfolio;
  const basePolicies = portfolio && typeof portfolio === 'object' && !Array.isArray(portfolio) &&
    Array.isArray(portfolio.limits) ? portfolio.limits : [];
  const scopedPolicies = Array.isArray(result.request.policies) ? result.request.policies.flatMap((entry) =>
    entry && typeof entry === 'object' && !Array.isArray(entry) && entry.scenario == null && entry.scope === 'total' ? [entry.limit] : []) : [];
  const policyCodes = new Set([...basePolicies, ...scopedPolicies].flatMap((limit) => {
    if (!limit || typeof limit !== 'object' || Array.isArray(limit) || limit.measure !== 'amount' ||
      limit.target !== 'expected_loss' || typeof limit.limit_id !== 'string') return [];
    const money = limit.money;
    return money && typeof money === 'object' && !Array.isArray(money) &&
      money.currency === basis.currency && money.scale === basis.scale ? [limit.limit_id] : [];
  }));
  const limits = [...new Map(candidates.flatMap((candidate) => candidate.checks)
    .filter((check) => check.scope === 'total' && check.scenario == null && check.threshold != null &&
      (check.metric === 'risk_adjusted_profit' || (check.metric === 'expected_loss' && policyCodes.has(check.code))))
    .map((check) => [check.code, check])).values()];
  const domain = (values: number[]) => {
    const low = Math.min(...values);
    const high = Math.max(...values);
    const pad = (high - low) * 0.08 || Math.max(1, Math.abs(high) * 0.08);
    return [low - pad, high + pad] as const;
  };
  const bounds = (metric: 'expected_loss' | 'risk_adjusted_profit') =>
    limits.filter((limit) => limit.metric === metric).map((limit) => Number(limit.threshold)).filter(Number.isFinite);
  const [left, right] = domain([...points.map(({ loss }) => Number(loss)), ...bounds('expected_loss')]);
  const [bottom, top] = domain([...points.map(({ profit }) => Number(profit)), ...bounds('risk_adjusted_profit')]);
  const x = (value: number) => 52 + 296 * ((value - left) / (right - left));
  const y = (value: number) => 146 - 120 * ((value - bottom) / (top - bottom));
  return (
    <section className="pf-section">
      <div className="pf-section-head"><h3>Risk and return</h3><small>Total portfolio · {portfolioUnitLabel(basis)}</small></div>
      {points.length ? (
        <>
          <svg className="pf-risk-plot" viewBox="0 0 366 180" role="group" aria-label="Risk-adjusted profit by complete expected loss">
            <text x="52" y="15">Risk-adjusted profit</text>
            <text x="348" y="173" textAnchor="end">Expected loss</text>
            <path className="pf-plot-axis" d="M52 26V146H348" />
            <text x="47" y="33" textAnchor="end">{portfolioMoney(String(top), basis, 1)}</text>
            <text x="47" y="145" textAnchor="end">{portfolioMoney(String(bottom), basis, 1)}</text>
            <text x="52" y="159">{portfolioMoney(String(left), basis, 1)}</text>
            <text x="348" y="159" textAnchor="end">{portfolioMoney(String(right), basis, 1)}</text>
            {limits.map((limit) => {
              const expectedLoss = limit.metric === 'expected_loss';
              const position = expectedLoss ? x(Number(limit.threshold)) : y(Number(limit.threshold));
              if (!Number.isFinite(position)) return null;
              return <line key={limit.code} className="pf-plot-limit"
                x1={expectedLoss ? position : 52} x2={expectedLoss ? position : 348}
                y1={expectedLoss ? 26 : position} y2={expectedLoss ? 146 : position}>
                <title>{human(limit.code)} · {portfolioMoney(limit.threshold, basis)}</title>
              </line>;
            })}
            {[...points].sort((a, b) => Number(selected.has(a.ordinal)) - Number(selected.has(b.ordinal))).map((point) => {
              const title = `#${point.ordinal} · ${CANDIDATE_LABELS[point.status]} · EL ${point.loss} · Profit ${point.profit}`;
              return <g key={point.ordinal} className={`pf-plot-point ${point.status}`}
                transform={`translate(${x(Number(point.loss))},${y(Number(point.profit))})`}
                role="button" tabIndex={0} aria-label={`Compare ${title}`} aria-pressed={compareIds.includes(point.ordinal)}
                onClick={() => onCompare(point.ordinal)} onKeyDown={(event) => {
                  if (event.key === 'Enter' || event.key === ' ') {
                    event.preventDefault();
                    onCompare(point.ordinal);
                  }
                }}>
                <title>{title}</title>
                {isFrontierOrdinal(point.ordinal, frontiers) && <circle r="7" className="pf-plot-frontier" />}
                <circle r={selected.has(point.ordinal) ? 5 : 4} className="pf-plot-dot" />
                {selected.has(point.ordinal) && <text x="9" y="-5">#{point.ordinal}</text>}
              </g>;
            })}
          </svg>
          <p className="pf-plot-key"><span>● Feasible</span><span>● Infeasible</span><span>● Incomplete / invalid</span><span>○ Pareto · # Selected</span></p>
        </>
      ) : <p className="pf-note">No candidates on this page have both complete expected loss and compatible profit.</p>}
      <p className="pf-note">{points.length} plotted of {candidates.length} on page {page + 1} · {total} candidates match the current filter.</p>
      {limits.length > 0 && <p className="pf-note">Dashed thresholds: {limits.map((limit) =>
        `${human(limit.code)} ${portfolioMoney(limit.threshold, basis)}`).join(' · ')}</p>}
    </section>
  );
}

function CandidateFindings({ candidate }: { candidate: OptimizationCandidate }) {
  const review = candidateReview(candidate);
  return (
    <>
      {review.breached.length > 0 && <small className="pf-breached"><strong>Breached</strong> {review.breached.join(' · ')}</small>}
      {review.missing.length > 0 && <small><strong>Missing evidence</strong> {review.missing.join(' · ')}</small>}
      {review.binding.length > 0 && <small><strong>Satisfied binding</strong> {review.binding.join(' · ')}</small>}
      {!review.breached.length && !review.binding.length && !review.missing.length && '—'}
    </>
  );
}

export function PortfolioOptimizationView({
  optResult,
  candidates,
  candidateTotal,
  filter,
  onFilter,
  page,
  pageSize,
  onPage,
  frontiers,
  basis,
}: {
  optResult: OptimizationResult | null;
  candidates: OptimizationCandidate[];
  candidateTotal: number;
  filter: CandidateFeasibility | '';
  onFilter: (next: CandidateFeasibility | '') => void;
  page: number;
  pageSize: number;
  onPage: (next: number) => void;
  frontiers: Frontier[];
  basis: MonetaryBasis;
}) {
  const [compareIds, setCompareIds] = useState<number[]>([]);
  const toggleCompare = (ord: number) =>
    setCompareIds((cur) => (cur.includes(ord) ? cur.filter((x) => x !== ord) : cur.length < 3 ? [...cur, ord] : cur));

  if (!optResult) {
    return <p className="pf-note">No optimization run selected. Submit an optimization job from the toolbar above.</p>;
  }
  const s = optResult.search;
  const compared = compareIds.length
    ? candidates.filter((c) => compareIds.includes(c.ordinal))
    : candidates.filter((c) => isFrontierOrdinal(c.ordinal, frontiers)).slice(0, 2);
  const comparison = compared[0];
  const adverseCheck = (candidate: OptimizationCandidate) => candidate.checks.find((check) =>
    check.scenario && check.scope === 'total' && check.metric === 'expected_loss' && check.code === 'required_stress_evidence');
  const showAdverse = candidates.some((candidate) => adverseCheck(candidate) || candidate.objectives.stressed_expected_loss != null);
  const allocation = [
    { label: 'Existing', data: optResult.existing },
    { label: 'Proposed allocation', data: comparison?.new },
    { label: 'Resulting portfolio', data: comparison?.total },
  ];

  return (
    <div style={{ display: 'grid', gap: 14 }}>
      <div className="pf-ledger-strip">
        <div>
          <span>Grid combinations</span>
          <strong>{s.grid_size}</strong>
          <small>{s.truncated ? 'Truncated at limit' : 'Full grid accounted'}</small>
        </div>
        <div>
          <span>Evaluated</span>
          <strong>{s.evaluated}</strong>
          <small>{portfolioPercent(s.evaluated_share, 1)} of grid</small>
        </div>
        <div>
          <span>Safely pruned</span>
          <strong>{s.safely_pruned}</strong>
          <small>{s.unevaluated} unevaluated</small>
        </div>
        {(['feasible', 'infeasible', 'incomplete', 'invalid'] as const).map((st) => (
          <div key={st}>
            <span>{CANDIDATE_LABELS[st]}</span>
            <strong>{optResult.status_counts[st] ?? 0}</strong>
            <small>{st === 'feasible' ? 'Pareto-eligible' : 'Excluded from frontier'}</small>
          </div>
        ))}
      </div>

      {s.truncated && (
        <div className="pf-banner pf-banner-warn">
          <strong>Search truncated:</strong> The discrete search reached its evaluation limit before exhausting every combination. Alternatives reflect evaluated points only.
        </div>
      )}

      <div className="pf-grid-2 pf-allocation-grid">
        <RiskReturnPlot candidates={candidates} frontiers={frontiers} result={optResult} basis={basis}
          total={candidateTotal} page={page} compareIds={compareIds} onCompare={toggleCompare} />
        <section className="pf-section">
          <div className="pf-section-head">
            <h3>Selected alternatives &amp; Pareto frontier</h3>
            <small>Feasible alternatives along the evaluated frontier</small>
          </div>
          {frontiers.length === 0 || frontiers.every((f) => f.ordinals.length === 0) ? (
            <p className="pf-note">No fully feasible candidates qualified for the Pareto frontier.</p>
          ) : (
            frontiers.map((f, idx) => {
              const grouped = [...new Set(f.selections.map((selection) => selection.candidate_ordinal))].map((ordinal) =>
                f.selections.filter((selection) => selection.candidate_ordinal === ordinal));
              const objectives = [...new Set(f.selections.flatMap((selection) => Object.keys(selection.objective_values)))];
              return (
              <div key={idx} className="pf-facility-card">
                <div className="pf-section-head">
                  <strong>
                    Frontier ordinals: {f.ordinals.map((o) => `#${o}`).join(', ')}
                  </strong>
                  <small>{f.profit_basis ? human(f.profit_basis) : 'Basis unstated'}</small>
                </div>
                <div className="pf-table-wrap">
                  <table className="pf-table">
                    <thead>
                      <tr>
                        <th>Purpose</th>
                        <th className="num">Cand.</th>
                        {objectives.map((obj) => (
                          <th key={obj} className="num">
                            {obj === 'risk_adjusted_profit'
                              ? 'Profit'
                              : obj === 'expected_loss'
                                ? 'EL'
                                : obj === 'stressed_expected_loss'
                                  ? 'Stressed EL'
                                  : obj === 'concentration'
                                    ? 'HHI'
                                    : obj === 'deployment'
                                      ? 'Deploy.'
                                      : human(obj)}
                          </th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {grouped.map(([sel, ...others]) => (
                        <tr key={sel.candidate_ordinal}>
                          <td>{[sel, ...others].map(({ purpose }) => human(purpose)).join(' · ')}</td>
                          <td className="num">#{sel.candidate_ordinal}</td>
                          {objectives.map((k) => {
                            const v = sel.objective_values[k];
                            return (
                            <td key={k} className="num">
                              {k.includes('raroc')
                                ? portfolioPercent(v, 2)
                                : k.includes('concentration') || k.includes('hhi')
                                  ? portfolioHhi(v, '0_to_1')
                                  : portfolioMoney(v, basis)}
                            </td>
                            );
                          })}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
              );
            })
          )}
        </section>
      </div>

      <section className="pf-section">
        <div className="pf-section-head"><h3>Existing and proposed exposure</h3>
          <small>{comparison ? `Candidate #${comparison.ordinal}` : 'Select a candidate from the current page'}</small></div>
        <div className="pf-table-wrap"><table className="pf-table">
          <thead><tr><th>Scope</th><th className="num">Committed</th><th className="num">EAD</th>
            <th className="num">Complete EL</th><th className="num">Risk-adjusted profit</th></tr></thead>
          <tbody>{allocation.filter(({ label }) => comparison || label === 'Existing').map(({ label, data }) => (
            <tr key={label}><td>{label}</td>
              <td className="num">{portfolioMoney(data?.exposure.committed, data?.money)}</td>
              <td className="num">{portfolioMoney(data?.exposure.ead, data?.money)}</td>
              <td className="num">{lossStatusSummary(data?.risk, data?.money).headline}</td>
              <td className="num">{portfolioMoney(data?.profitability.risk_adjusted_profit, data?.money)}</td>
            </tr>
          ))}</tbody>
        </table></div>
        <p className="pf-note">{optResult.disclaimer}</p>
      </section>

      <section className="pf-section">
        <div className="pf-section-head">
          <h3>Evaluated candidates ({candidateTotal})</h3>
          <div className="pf-subtabs">
            {(['', 'feasible', 'infeasible', 'incomplete', 'invalid'] as const).map((st) => (
              <button
                key={st || 'all'}
                type="button"
                className={filter === st ? 'is-active' : undefined}
                onClick={() => { onFilter(st); onPage(0); }}
              >
                {st ? CANDIDATE_LABELS[st] : 'All'}
              </button>
            ))}
          </div>
        </div>
        <div className="pf-table-wrap">
          <table className="pf-table">
            <thead>
              <tr>
                <th>Cmp</th>
                <th>Ordinal</th>
                <th>Status</th>
                <th>Allocations</th>
                <th className="num">Deployed</th>
                <th className="num">Unalloc.</th>
                <th className="num">Total EL</th>
                {showAdverse && <th className="num">Stressed EL</th>}
                <th className="num">Profit</th>
                <th className="num">RAROC</th>
                <th>Constraint findings</th>
              </tr>
            </thead>
            <tbody>
              {candidates.map((c) => {
                const pareto = isFrontierOrdinal(c.ordinal, frontiers);
                const totLoss = c.total?.risk;
                return (
                  <tr key={c.ordinal} className={compareIds.includes(c.ordinal) ? 'is-selected' : undefined}>
                    <td>
                      <input
                        type="checkbox"
                        aria-label={`Compare candidate ${c.ordinal}`}
                        checked={compareIds.includes(c.ordinal)}
                        onChange={() => toggleCompare(c.ordinal)}
                      />
                    </td>
                    <td>
                      <strong>#{c.ordinal}</strong>
                      {pareto && <small className="pf-delta-good">Pareto</small>}
                    </td>
                    <td><span className={`pf-pill ${pillTone(c.status)}`}>{CANDIDATE_LABELS[c.status]}</span></td>
                    <td>
                      {c.allocations.map((a) => `${a.opportunity_id}: ${portfolioMoney(a.commitment, basis)}`).join(' · ')}
                    </td>
                    <td className="num">{portfolioMoney(c.deployment, basis)}</td>
                    <td className="num">{portfolioMoney(c.unallocated_budget, basis)}</td>
                    <td className="num">
                      {totLoss?.expected_loss != null
                        ? portfolioMoney(totLoss.expected_loss, basis)
                        : totLoss?.known_loss != null
                          ? `Unavailable · known ${portfolioMoney(totLoss.known_loss, basis)} (${portfolioPercent(totLoss.coverage, 0)})`
                          : 'Unavailable'}
                    </td>
                    {showAdverse && <td className="num">
                      {portfolioMoney(c.objectives.stressed_expected_loss ?? adverseCheck(c)?.actual, basis)}
                      {c.objectives.stressed_expected_loss == null && adverseCheck(c)?.scenario &&
                        <small>{adverseCheck(c)?.scenario}</small>}
                    </td>}
                    <td className="num">{portfolioMoney(c.objectives.risk_adjusted_profit, basis)}</td>
                    <td className="num">{portfolioPercent(c.total?.profitability.raroc, 2)}</td>
                    <td><CandidateFindings candidate={c} /></td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <div className="pf-pager">
          <button type="button" className="pf-btn" disabled={page <= 0} onClick={() => onPage(page - 1)}>Previous</button>
          <span>Page {page + 1} · {candidateTotal} total</span>
          <button type="button" className="pf-btn" disabled={(page + 1) * pageSize >= candidateTotal} onClick={() => onPage(page + 1)}>Next</button>
        </div>
      </section>

      {compared.length > 0 && (
        <section className="pf-section">
          <h3>Aligned candidate comparison</h3>
          <div className="pf-table-wrap">
            <table className="pf-table">
              <thead>
                <tr>
                  <th>Metric</th>
                  {compared.map((c) => (
                    <th key={c.ordinal} className="num">
                      Candidate #{c.ordinal} ({CANDIDATE_LABELS[c.status]})
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td>Constraint findings</td>
                  {compared.map((c) => <td key={c.ordinal}><CandidateFindings candidate={c} /></td>)}
                </tr>
                <tr>
                  <td>Deployment</td>
                  {compared.map((c) => <td key={c.ordinal} className="num">{portfolioMoney(c.deployment, basis)}</td>)}
                </tr>
                <tr>
                  <td>Total expected loss</td>
                  {compared.map((c) => <td key={c.ordinal} className="num">{lossStatusSummary(c.total?.risk, basis).headline}</td>)}
                </tr>
                <tr>
                  <td>Expected-loss coverage</td>
                  {compared.map((c) => <td key={c.ordinal} className="num">{portfolioPercent(c.total?.risk.coverage, 1)}</td>)}
                </tr>
                {showAdverse && <tr>
                  <td>Stressed expected loss</td>
                  {compared.map((c) => <td key={c.ordinal} className="num">
                    {portfolioMoney(c.objectives.stressed_expected_loss ?? adverseCheck(c)?.actual, basis)}
                  </td>)}
                </tr>}
                <tr>
                  <td>Risk-adjusted profit</td>
                  {compared.map((c) => <td key={c.ordinal} className="num">{portfolioMoney(c.objectives.risk_adjusted_profit, basis)}</td>)}
                </tr>
                <tr>
                  <td>Economic capital (total)</td>
                  {compared.map((c) => <td key={c.ordinal} className="num">{portfolioMoney(c.capital_usage.total, basis)}</td>)}
                </tr>
                <tr>
                  <td>Annualized RAROC</td>
                  {compared.map((c) => <td key={c.ordinal} className="num">{portfolioPercent(c.total?.profitability.raroc, 2)}</td>)}
                </tr>
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}
