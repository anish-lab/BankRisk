import { dateLabel, human } from './format';
import type {
  Frontier,
  MonetaryBasis,
  OptimizationResult,
  PortfolioConfigHeader,
  PortfolioResult,
  PortfolioRunDetail,
  PortfolioSlice,
  ScenarioResult,
} from './portfolio-api';
import {
  lossStatusSummary,
  portfolioEffectiveCount,
  portfolioHhi,
  portfolioMemoApplicability,
  portfolioMoney,
  portfolioPercent,
  portfolioUnitLabel,
} from './portfolio-format';

function sliceFromRun(run: PortfolioRunDetail): PortfolioSlice | null {
  const res = run.result as (PortfolioResult | { baseline?: ScenarioResult; existing?: PortfolioSlice }) | null;
  if (!res) return null;
  if ('native' in res) return res.pro_forma ?? res.converted[0] ?? res.native[0] ?? null;
  if ('baseline' in res && res.baseline?.portfolio) {
    const p = res.baseline.portfolio;
    return p.pro_forma ?? p.converted[0] ?? p.native[0] ?? null;
  }
  if ('existing' in res && res.existing) return res.existing;
  return null;
}

export function PortfolioMemoView({
  config,
  run,
  versionNumber,
  configSha256,
  scenarios,
  frontiers,
  basis,
}: {
  config: PortfolioConfigHeader;
  run: PortfolioRunDetail;
  versionNumber: number;
  configSha256: string;
  scenarios: ScenarioResult[];
  frontiers: Frontier[];
  basis: MonetaryBasis;
}) {
  const app = portfolioMemoApplicability(run);
  const slice = sliceFromRun(run);
  const loss = lossStatusSummary(slice?.risk, basis);
  const opt = run.kind === 'optimization' ? (run.result as unknown as OptimizationResult) : null;

  return (
    <div style={{ display: 'grid', gap: 10 }}>
      <div className="pf-toolbar pf-no-print">
        <div>
          <strong>A4 Portfolio Risk Memorandum</strong>
          <div className="pf-meta">{app.scopeNote}</div>
        </div>
        <div className="pf-toolbar-actions">
          <button type="button" className="pf-btn pf-btn-primary" onClick={() => window.print()}>
            Print / Save A4 PDF
          </button>
        </div>
      </div>

      <article className="pf-memo" aria-label="Portfolio Risk Memorandum">
        <header className="pf-memo-head">
          <div>
            <h2>{config.name}</h2>
            <p>
              BankRisk Portfolio Risk Memorandum · {app.label}
            </p>
          </div>
          <div style={{ textAlign: 'right', fontFamily: 'Inter, sans-serif', fontSize: 10.5, color: '#4c5751' }}>
            <div><strong>Version:</strong> v{versionNumber}</div>
            <div><strong>Currency / Unit:</strong> {portfolioUnitLabel(basis)}</div>
            <div><strong>Run recorded:</strong> {dateLabel(run.created_at)}</div>
          </div>
        </header>

        <section className="pf-memo-section">
          <h3>1. Exposure &amp; credit loss summary</h3>
          {slice ? (
            <table className="pf-table">
              <tbody>
                <tr>
                  <th>Committed capital</th>
                  <td className="num">{portfolioMoney(slice.exposure.committed, basis)}</td>
                  <th>Outstanding principal</th>
                  <td className="num">{portfolioMoney(slice.exposure.outstanding, basis)}</td>
                </tr>
                <tr>
                  <th>Undrawn commitments</th>
                  <td className="num">{portfolioMoney(slice.exposure.undrawn, basis)}</td>
                  <th>Exposure at default (EAD)</th>
                  <td className="num">{portfolioMoney(slice.exposure.ead, basis)}</td>
                </tr>
                <tr>
                  <th>Complete expected loss</th>
                  <td className="num">{loss.complete ? loss.headline : 'Unavailable'}</td>
                  <th>Expected-loss coverage</th>
                  <td className="num">{portfolioPercent(slice.risk.coverage, 1)}</td>
                </tr>
                <tr>
                  <th>Known partial expected loss</th>
                  <td className="num">{portfolioMoney(slice.risk.known_loss, basis)}</td>
                  <th>Annualized RAROC</th>
                  <td className="num">{portfolioPercent(slice.profitability.raroc, 2)}</td>
                </tr>
              </tbody>
            </table>
          ) : (
            <p className="pf-note">No exposure slice available inside this execution payload.</p>
          )}
          {!loss.complete && (
            <p className="pf-note" style={{ marginTop: 6 }}>
              <strong>Coverage note:</strong> {loss.detail}. Missing credit-loss observations are retained as unavailable, never zero.
            </p>
          )}
          {slice && slice.profitability.missing_facility_ids.length > 0 && (
            <p className="pf-note">Pricing evidence missing for {slice.profitability.missing_facility_ids.length} facilities.</p>
          )}
          {slice && slice.maturity.groups.some((group) => group.category == null) && (
            <p className="pf-note">One or more facilities lack a maturity date.</p>
          )}
        </section>

        {slice && (
          <section className="pf-memo-section">
            <h3>2. Concentration &amp; policy diagnostics</h3>
            <table className="pf-table">
              <thead>
                <tr>
                  <th>Concentration metric</th>
                  <th className="num">Value</th>
                  <th>Top borrowers</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td>Top-N borrower share</td>
                  <td className="num">{portfolioPercent(slice.concentration.top_n_share, 2)}</td>
                  <td>{slice.concentration.top_n_borrowers.join(', ') || 'Unavailable'}</td>
                </tr>
                <tr>
                  <td>HHI (0–1 / 0–10,000)</td>
                  <td className="num">
                    {portfolioHhi(slice.concentration.hhi_0_to_1)} / {portfolioHhi(slice.concentration.hhi_0_to_10000, '0_to_10000')}
                  </td>
                  <td>Eff. borrower count: {portfolioEffectiveCount(slice.concentration.effective_borrower_count)}</td>
                </tr>
              </tbody>
            </table>
            {slice.policies.length === 0 ? (
              <p className="pf-note">No policy limits configured for this portfolio version.</p>
            ) : (
              <table className="pf-table" style={{ marginTop: 8 }}>
                <thead>
                  <tr>
                    <th>Limit</th>
                    <th>Target</th>
                    <th className="num">Actual</th>
                    <th className="num">Threshold</th>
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
                        <td>{p.limit.limit_id}</td>
                        <td>{human(p.limit.target)}{p.category ? ` (${p.category})` : ''}</td>
                        <td className="num">{fmt(p.actual)}</td>
                        <td className="num">{fmt(p.limit.threshold)}</td>
                        <td>{human(p.status)}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            )}
          </section>
        )}

        {app.includesStress && scenarios.length > 0 && (
          <section className="pf-memo-section">
            <h3>3. Stress scenario findings</h3>
            <table className="pf-table">
              <thead>
                <tr>
                  <th>Scenario</th>
                  <th>Status</th>
                  <th className="num">EAD</th>
                  <th className="num">Complete EL</th>
                  <th className="num">Known EL</th>
                  <th className="num">Coverage</th>
                </tr>
              </thead>
              <tbody>
                {scenarios.map((s) => {
                  const scSlice = sliceFromRun({ ...run, result: s.portfolio as unknown as PortfolioRunDetail['result'] });
                  return (
                    <tr key={s.scenario.name}>
                      <td>{s.scenario.name}</td>
                      <td>{human(s.status)}</td>
                      <td className="num">{portfolioMoney(scSlice?.exposure.ead, scSlice?.money)}</td>
                      <td className="num">{portfolioMoney(scSlice?.risk.expected_loss, scSlice?.money)}</td>
                      <td className="num">{portfolioMoney(scSlice?.risk.known_loss, scSlice?.money)}</td>
                      <td className="num">{portfolioPercent(scSlice?.risk.coverage, 1)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </section>
        )}

        {app.includesOptimization && opt && (
          <section className="pf-memo-section">
            <h3>3. Optimization &amp; selected alternatives</h3>
            <p className="pf-note">
              Evaluated {opt.search.evaluated} of {opt.search.grid_size} combinations ({opt.search.safely_pruned} pruned
              {opt.search.truncated ? ', search truncated' : ''}). Feasible: {opt.status_counts.feasible ?? 0},
              Infeasible: {opt.status_counts.infeasible ?? 0}, Incomplete: {opt.status_counts.incomplete ?? 0}.
            </p>
            {frontiers.map((f, idx) => (
              <table key={idx} className="pf-table" style={{ marginTop: 6 }}>
                <thead>
                  <tr>
                    <th>Selection purpose</th>
                    <th className="num">Candidate</th>
                    {Object.keys(f.selections[0]?.objective_values ?? {}).map((k) => (
                      <th key={k} className="num">{human(k)}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {f.selections.map((sel) => (
                    <tr key={`${sel.purpose}:${sel.candidate_ordinal}`}>
                      <td>{human(sel.purpose)}</td>
                      <td className="num">#{sel.candidate_ordinal}</td>
                      {Object.entries(sel.objective_values).map(([k, v]) => (
                        <td key={k} className="num">
                          {k.includes('raroc')
                            ? portfolioPercent(v, 2)
                            : k.includes('concentration') || k.includes('hhi')
                              ? portfolioHhi(v, '0_to_1')
                              : portfolioMoney(v, basis)}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            ))}
          </section>
        )}

        <section className="pf-memo-section">
          <h3>{app.includesStress || app.includesOptimization ? '4' : '3'}. Lineage &amp; disclosures</h3>
          <dl className="pf-kv">
            <div><dt>Run ID</dt><dd><code>{run.id}</code></dd></div>
            <div><dt>Config version ID</dt><dd><code>{run.config_version_id}</code></dd></div>
            <div><dt>Engine version</dt><dd>{run.engine_version}</dd></div>
            <div><dt>Config SHA-256</dt><dd><code>{configSha256}</code></dd></div>
            <div><dt>Input SHA-256</dt><dd><code>{run.input_sha256}</code></dd></div>
            <div><dt>Result SHA-256</dt><dd><code>{run.result_sha256}</code></dd></div>
          </dl>
          <ul className="pf-note" style={{ margin: '8px 0 0', paddingLeft: 18 }}>
            {run.disclosures.map((d) => <li key={d}>{d}</li>)}
          </ul>
        </section>

        <div className="pf-memo-disclaimer">
          <strong>Analyst review disclaimer:</strong> This deterministic memorandum reports illustrative portfolio analytics bound strictly to a single immutable run. It does not constitute an executed loan, autonomous credit approval, or regulatory capital calculation. Independent analyst approval is required.
        </div>
      </article>
    </div>
  );
}
