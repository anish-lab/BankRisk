import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { createRoot } from 'react-dom/client';
import '@fontsource-variable/inter';
import { all, ApiError, request } from './api';
import type {
  Company,
  Field,
  Ratio,
  Result,
  Run,
  Statement,
  Trend,
  TrendSeries,
  YoYTrend,
  User,
  Validation,
  Warning,
} from './api';
import {
  basisKey,
  basisLabel,
  dateLabel,
  fiscalYear,
  formatDecimal,
  formatRatio,
  human,
  monetaryScale,
  moneyUnit,
} from './format';
import {
  Empty,
  EvidenceDrawer,
  PerformanceChart,
  SectionTitle,
  Select,
  Status,
  YoY,
} from './components';
import type { DetailTarget } from './components';
import {
  RatiosView,
  StatementsView,
  TrendsView,
  WorkingCapitalView,
} from './financial-views';
import { PeerView, RiskView, ValidationView } from './review-views';
import { DocumentsView, WorkspaceView } from './operations';
import { ModelingView } from './modeling';
import { CorporateBankingView } from './credit';
import { AdvisoryWorkspace } from './advisory';
import { PortfolioWorkspace } from './portfolio';
import { readView, views } from './research';
import type { ResearchContext, View } from './research';
import './styles.css';
import './screens.css';
import './modeling.css';
import './credit.css';

declare const __BANKRISK_DEMO__: boolean;

let demoSession: Promise<Response> | undefined;

async function initialUser(signal: AbortSignal) {
  try {
    return await request<User>('/auth/me', { signal });
  } catch (error) {
    if (!(error instanceof ApiError) || error.status !== 401) throw error;
  }
  if (
    !import.meta.env.DEV ||
    !__BANKRISK_DEMO__ ||
    window.location.origin !== 'http://localhost:5173' ||
    signal.aborted
  )
    return null;
  // React development remounts share the same attempt and cookie response.
  demoSession ??= fetch('/__bankrisk_demo/session', {
    method: 'POST',
    credentials: 'same-origin',
  });
  try {
    if (!(await demoSession).ok || signal.aborted) return null;
    return await request<User>('/auth/me', { signal });
  } catch {
    return null;
  }
}

const fieldRows = [
  ['revenue_operations', 'Revenue from operations'],
  ['profit_after_tax', 'Profit after tax'],
  ['cash_flow_operations', 'Operating cash flow'],
  ['total_assets', 'Total assets'],
  ['total_equity', 'Total equity'],
  ['cash_cash_equivalents', 'Cash & cash equivalents'],
] as const;
const ratioRows = [
  ['current_ratio', 'Current ratio'],
  ['net_profit_margin', 'Net profit margin'],
  ['roe_total_equity', 'Return on equity'],
  ['debt_to_equity_excl_leases', 'Debt / equity (excl. leases)'],
] as const;

function Brand() {
  return (
    <span className="brand">
      <span className="brand-mark" aria-hidden="true">
        <i />
        <i />
        <i />
      </span>
      BankRisk<span className="brand-period">.</span>
    </span>
  );
}

function SignIn({ onSignIn }: { onSignIn: (user: User) => void }) {
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError('');
    const form = new FormData(event.currentTarget);
    try {
      onSignIn(
        await request<User>('/auth/login', {
          method: 'POST',
          body: JSON.stringify(Object.fromEntries(form)),
        })
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Sign-in failed');
    } finally {
      setBusy(false);
    }
  }
  return (
    <main className="signin">
      <Brand />
      <div className="signin-panel">
        <h1>Sign in to BankRisk</h1>
        <form onSubmit={submit}>
          <label>
            Email
            <input name="email" type="email" autoComplete="username" required />
          </label>
          <label>
            Password
            <input
              name="password"
              type="password"
              autoComplete="current-password"
              required
            />
          </label>
          {error && (
            <p className="error-message" role="alert">
              {error}
            </p>
          )}
          <button className="primary-button" disabled={busy}>
            {busy ? 'Signing in…' : 'Sign in'}
          </button>
        </form>
      </div>
    </main>
  );
}

type AnalysisData = {
  ratios: Result<Ratio>[];
  validations: Result<Validation>[];
  financial: Result<Warning>[];
  quality: Result<Warning>[];
  trends: TrendSeries[];
  yoy: YoYTrend[];
};

function findField(
  statements: Statement[],
  code: string,
  period: string
): Field | undefined {
  const fields = statements
    .filter((s) => s.end === period)
    .flatMap((s) => s.fields)
    .filter((f) => f.key.code === code);
  // Retain ambiguity instead of selecting an arbitrary reported context.
  return fields.length === 1 ? fields[0] : undefined;
}

function Workspace({
  user,
  onSignOut,
  onUnauthenticated,
}: {
  user: User;
  onSignOut: () => void;
  onUnauthenticated: () => void;
}) {
  const search = new URLSearchParams(window.location.search);
  const [view, setView] = useState(() => readView(search));
  const [companies, setCompanies] = useState<Company[]>([]);
  const [runs, setRuns] = useState<Run[]>([]);
  const [runId, setRunId] = useState(search.get('run') ?? '');
  const [companyId, setCompanyId] = useState(search.get('company') ?? '');
  const [basisChoice, setBasisChoice] = useState(search.get('basis') ?? '');
  const [periodChoice, setPeriodChoice] = useState(search.get('period') ?? '');
  const [statementResult, setStatementResult] = useState<{
    key: string;
    data: Statement[];
  } | null>(null);
  const [analysisResult, setAnalysisResult] = useState<{
    key: string;
    data: AnalysisData;
  } | null>(null);
  const [error, setError] = useState('');
  const [initial, setInitial] = useState(true);
  const [revision, refresh] = useState(0);
  const [detail, setDetail] = useState<DetailTarget | null>(null);
  const [expanded, setExpanded] = useState(false);
  const closeDetail = useCallback(() => setDetail(null), []);
  const handleError = useCallback(
    (e: unknown) => {
      if (e instanceof ApiError && e.status === 401) onUnauthenticated();
      else
        setError(
          e instanceof Error ? e.message : 'Unable to load financial data'
        );
    },
    [onUnauthenticated]
  );

  useEffect(() => {
    const controller = new AbortController();
    setInitial(true);
    setError('');
    Promise.all([
      all<Company>('/companies', {}, controller.signal),
      all<Run>('/analysis-runs', { status: 'completed' }, controller.signal),
    ])
      .then(([cs, rs]) => {
        if (!controller.signal.aborted) {
          setCompanies(cs);
          setRuns(rs);
          setRunId((id) =>
            rs.some((r) => r.id === id) ? id : (rs[0]?.id ?? '')
          );
          setInitial(false);
        }
      })
      .catch((e) => {
        if (!controller.signal.aborted) {
          handleError(e);
          setInitial(false);
        }
      });
    return () => controller.abort();
  }, [revision, handleError]);
  const run = runs.find((r) => r.id === runId);
  const activeCompany =
    companies.find((c) => c.id === companyId) ??
    companies.find(
      (c) =>
        !run?.parameters?.company_ids ||
        run.parameters.company_ids.includes(c.id)
    ) ??
    companies[0];
  const statementKey = `${runId}/${activeCompany?.id ?? ''}/${revision}`;
  const statements =
    statementResult?.key === statementKey ? statementResult.data : null;
  useEffect(() => {
    if (!runId || !activeCompany) return;
    const controller = new AbortController();
    setError('');
    setDetail(null);
    all<Statement>(
      `/analysis-runs/${runId}/statements`,
      { company_id: activeCompany.id },
      controller.signal
    )
      .then((data) => {
        if (!controller.signal.aborted)
          setStatementResult({ key: statementKey, data });
      })
      .catch((e) => {
        if (!controller.signal.aborted) handleError(e);
      });
    return () => controller.abort();
  }, [runId, activeCompany?.id, statementKey, handleError]);
  const bases = useMemo(
    () =>
      [
        ...new Map(
          (statements ?? []).map((s) => [basisKey(s.basis), s.basis])
        ).values(),
      ].sort(
        (a, b) =>
          Number(b.scope === 'consolidated') -
            Number(a.scope === 'consolidated') ||
          Number(b.standard !== null) - Number(a.standard !== null)
      ),
    [statements]
  );
  const basis = bases.find((b) => basisKey(b) === basisChoice) ?? bases[0];
  const scoped = (statements ?? []).filter(
    (s) => basis && basisKey(s.basis) === basisKey(basis)
  );
  const periods = [...new Set(scoped.map((s) => s.end))].sort().reverse();
  const period = periods.includes(periodChoice) ? periodChoice : periods[0];
  const previous = periods.find((p) => p < period);
  const scopedKey = basis && basisKey(basis);
  const analysisKey = JSON.stringify([statementKey, scopedKey, period]);
  const analysis =
    analysisResult?.key === analysisKey ? analysisResult.data : null;
  useEffect(() => {
    if (
      view !== 'overview' ||
      !runId ||
      !activeCompany ||
      !basis ||
      !period ||
      statements === null
    )
      return;
    const controller = new AbortController();
    setError('');
    setDetail(null);
    setExpanded(false);
    const root = `/analysis-runs/${runId}`;
    const common = {
      company_id: activeCompany.id,
      scope: basis.scope,
      standard: basis.standard ?? 'UNCONFIRMED',
      currency: basis.currency,
    };
    const dated = { ...common, period_end: period };
    Promise.all([
      all<Result<Ratio>>(root + '/ratios', dated, controller.signal),
      all<Result<Validation>>(root + '/validations', dated, controller.signal),
      all<Result<Warning>>(
        root + '/financial-risk-warnings',
        dated,
        controller.signal
      ),
      all<Result<Warning>>(
        root + '/data-quality-warnings',
        dated,
        controller.signal
      ),
      all<Trend>(root + '/trends', common, controller.signal),
    ])
      .then(([ratios, validations, financial, quality, trends]) => {
        if (!controller.signal.aborted)
          setAnalysisResult({
            key: analysisKey,
            data: {
              ratios,
              validations,
              financial,
              quality,
              trends: trends.filter((t) => t.kind === 'series'),
              yoy: trends.filter((t) => t.kind === 'yoy'),
            },
          });
      })
      .catch((e) => {
        if (!controller.signal.aborted) handleError(e);
      });
    return () => controller.abort();
  }, [
    runId,
    activeCompany?.id,
    scopedKey,
    period,
    statements,
    analysisKey,
    handleError,
    view,
  ]);
  useEffect(() => {
    if (initial) return;
    const params = new URLSearchParams({ view });
    if (runId) params.set('run', runId);
    if (activeCompany) params.set('company', activeCompany.id);
    if (scopedKey || basisChoice) params.set('basis', scopedKey ?? basisChoice);
    if (period || periodChoice) params.set('period', period ?? periodChoice);
    window.history.replaceState({}, '', `?${params.toString()}`);
  }, [
    initial,
    view,
    runId,
    activeCompany?.id,
    scopedKey,
    basisChoice,
    period,
    periodChoice,
  ]);
  useEffect(() => {
    const restore = () => {
      const params = new URLSearchParams(window.location.search);
      setView(readView(params));
      setRunId(params.get('run') ?? '');
      setCompanyId(params.get('company') ?? '');
      setBasisChoice(params.get('basis') ?? '');
      setPeriodChoice(params.get('period') ?? '');
      setDetail(null);
    };
    window.addEventListener('popstate', restore);
    return () => window.removeEventListener('popstate', restore);
  }, []);

  function navigate(next: View) {
    if (next === view) return;
    const params = new URLSearchParams(window.location.search);
    params.set('view', next);
    window.history.pushState({}, '', `?${params}`);
    setDetail(null);
    setView(next);
  }
  function openRun(id: string, company?: string) {
    if (company) setCompanyId(company);
    setRunId(id);
    refresh((n) => n + 1);
    navigate('overview');
  }
  function saveCompany(company: Company) {
    setCompanies((items) =>
      [...items.filter((c) => c.id !== company.id), company].sort((a, b) =>
        a.legal_name.localeCompare(b.legal_name)
      )
    );
    setCompanyId(company.id);
  }

  async function signOut() {
    try {
      await request('/auth/logout', { method: 'POST' });
      onSignOut();
    } catch (e) {
      handleError(e);
    }
  }
  const field = (code: string, when = period) =>
    when ? findField(scoped, code, when) : undefined;
  const openField = (label: string, value: Field) =>
    setDetail({
      label,
      field: value,
      observationIds: [
        ...new Set(
          [
            value.selected_id,
            ...value.evidence.map((e) => e.observation_id),
          ].filter((x): x is string => !!x)
        ),
      ],
    });
  const revenue = field('revenue_operations');
  const profit = field('profit_after_tax');
  const financialActive =
    analysis?.financial.filter((r) => r.result.status === 'TRIGGERED') ?? [];
  const qualityActive =
    analysis?.quality.filter(
      (r) =>
        r.result.status === 'TRIGGERED' || r.result.status === 'REVIEW_REQUIRED'
    ) ?? [];
  const qualityTriggered = qualityActive.filter(
    (w) => w.result.status === 'TRIGGERED'
  ).length;
  const yoyFor = (code: string) => {
    const matches = analysis?.yoy.filter(
      ({ result }) =>
        result.metric_code === code && result.current_end === period
    );
    return matches?.length === 1 ? matches[0].result : undefined;
  };
  const severity = (w: Result<Warning>) =>
    ['critical', 'high', 'moderate', 'low'].indexOf(w.result.severity ?? '') ===
    -1
      ? 4
      : ['critical', 'high', 'moderate', 'low'].indexOf(
          w.result.severity ?? ''
        );
  const review = [...financialActive, ...qualityActive].sort(
    (a, b) => severity(a) - severity(b)
  );
  const validationCounts = [
    'PASS',
    'FAIL',
    'REVIEW_REQUIRED',
    'INSUFFICIENT_DATA',
  ].map((status) => ({
    status,
    count:
      analysis?.validations.filter((v) => v.result.status === status).length ??
      0,
  }));
  return (
    <>
      <header className="masthead">
        <div className="masthead-left">
          <Brand />
          <span className="masthead-divider" />
          <span className="workspace-name">
            {view === 'advisory' ? 'Financial advisory' : view === 'portfolio' ? 'Portfolio risk' : 'Company research'}
          </span>
        </div>
        <div className="masthead-right">
          <span className="session-role">{human(user.role)}</span>
          <button className="text-button" onClick={signOut}>
            Sign out
          </button>
        </div>
      </header>
      <main className="workspace">
        {view !== 'credit' && view !== 'advisory' && view !== 'portfolio' && (
          <nav className="context" aria-label="Analysis selection">
          <Select
            label="Company"
            value={activeCompany?.id ?? ''}
            onChange={(id) => {
              setCompanyId(id);
              setBasisChoice('');
              setPeriodChoice('');
            }}
          >
            {!companies.length && <option value="">No companies</option>}
            {companies.map((c) => (
              <option key={c.id} value={c.id}>
                {c.legal_name}
              </option>
            ))}
          </Select>
          <Select
            label="Reporting period"
            value={period ?? ''}
            onChange={setPeriodChoice}
          >
            {!periods.length && <option value="">—</option>}
            {periods.map((p) => (
              <option key={p} value={p}>
                {fiscalYear(p)} · {dateLabel(p)}
              </option>
            ))}
          </Select>
          <Select
            label="Reporting basis"
            value={scopedKey ?? ''}
            onChange={setBasisChoice}
          >
            {!bases.length && <option value="">—</option>}
            {bases.map((b) => (
              <option value={basisKey(b)} key={basisKey(b)}>
                {basisLabel(b)}
              </option>
            ))}
          </Select>
          <div className="context-run">
            <Select
              label="Analysis run"
              value={runId}
              onChange={(id) => {
                setRunId(id);
                setBasisChoice('');
                setPeriodChoice('');
              }}
            >
              {!runs.length && <option value="">No completed runs</option>}
              {runs.map((r) => (
                <option key={r.id} value={r.id}>
                  {dateLabel(r.created_at)} · {r.id.slice(0, 8)}
                </option>
              ))}
            </Select>
            <button
              className="quiet-button"
              title="Refresh available analyses"
              onClick={() => refresh((n) => n + 1)}
            >
              Refresh
            </button>
          </div>
        </nav>
        )}
        {error && (
          <div className="error-banner" role="alert">
            {error}
            <button onClick={() => refresh((n) => n + 1)}>Retry</button>
          </div>
        )}
        {initial ? (
          <Empty>Loading workspace…</Empty>
        ) : (
          <>
            {activeCompany && view !== 'credit' && view !== 'advisory' && view !== 'portfolio' && (
              <div className="company-heading">
                <div>
                  <h1>{activeCompany.legal_name}</h1>
                  <div className="company-meta">
                    {[
                      activeCompany.ticker,
                      activeCompany.industry || activeCompany.sector,
                      period ? `Year ended ${dateLabel(period)}` : null,
                    ]
                      .filter(Boolean)
                      .join('  ·  ')}
                  </div>
                </div>
                {basis && (
                  <div className="basis-meta">
                    <span>
                      {human(basis.scope)} / {basis.currency}
                    </span>
                    <small>
                      {basis.standard ?? 'Accounting standard unconfirmed'}
                    </small>
                  </div>
                )}
              </div>
            )}
            <nav className="research-tabs" aria-label="Company research views">
              {views.map(([id, label]) => (
                <button
                  type="button"
                  key={id}
                  onClick={() => navigate(id)}
                  className={id === view ? 'active' : undefined}
                  aria-current={id === view ? 'page' : undefined}
                >
                  {label}
                </button>
              ))}
            </nav>
            {view === 'modeling' ? (
              <ModelingView
                key={`${activeCompany?.id ?? 'none'}/${basis ? basisKey(basis) : 'none'}`}
                company={activeCompany}
                user={user}
                basis={basis}
                period={period}
                analysisRunId={runId}
              />
            ) : view === 'credit' ? (
              <CorporateBankingView
                key={`credit-${activeCompany?.id ?? 'none'}`}
                company={activeCompany}
                companies={companies}
                onSelectCompany={setCompanyId}
                user={user}
                basis={basis}
                period={period}
                analysisRunId={runId}
              />
            ) : view === 'advisory' ? (
              <AdvisoryWorkspace
                key={`advisory-${activeCompany?.id ?? 'none'}`}
                company={activeCompany}
                companies={companies}
                onSelectCompany={setCompanyId}
                user={user}
                period={period}
                basis={basis}
              />
            ) : view === 'portfolio' ? (
              <PortfolioWorkspace key={`portfolio-${user.id}`} user={user} />
            ) : view === 'documents' ? (
              <DocumentsView
                key={activeCompany?.id}
                company={activeCompany}
                user={user}
                onOpenRun={openRun}
              />
            ) : view === 'workspace' ? (
              <WorkspaceView
                companies={companies}
                company={activeCompany}
                user={user}
                selectedRun={runId}
                onCompany={setCompanyId}
                onOpenRun={openRun}
                onSaved={saveCompany}
              />
            ) : !activeCompany || !runId ? (
              <Empty>
                No completed analysis is selected. Open a saved run in Workspace
                or process a report in Documents.
              </Empty>
            ) : statements === null ? (
              <Empty>Loading reported statements…</Empty>
            ) : !basis || !period ? (
              <Empty>
                No prepared statements for this company and analysis.
              </Empty>
            ) : view !== 'overview' ? (
              <ResearchView
                key={`${view}/${statementKey}/${scopedKey}`}
                view={view}
                context={{
                  runId,
                  companyId: activeCompany.id,
                  basis,
                  period,
                  openDetail: setDetail,
                }}
                groups={scoped}
                periods={periods}
              />
            ) : (
              <div className="research-grid">
                <div className="primary-column">
                  <section className="performance-section">
                    <SectionTitle
                      title="Operating performance"
                      meta={
                        <span>
                          {fiscalYear(period)} · {moneyUnit(basis.currency)}
                        </span>
                      }
                    />
                    <div className="performance-summary">
                      <div>
                        <span>Revenue from operations</span>
                        <button
                          className="metric-value"
                          disabled={!revenue}
                          onClick={() =>
                            revenue &&
                            openField('Revenue from operations', revenue)
                          }
                        >
                          {formatDecimal(
                            revenue?.value,
                            monetaryScale(basis.currency),
                            0
                          )}
                        </button>
                        <div className="metric-context">
                          <Status status={revenue?.status ?? 'unavailable'} />
                          <YoY change={yoyFor('revenue_operations')} />
                        </div>
                      </div>
                      <div>
                        <span>Profit after tax</span>
                        <button
                          className="metric-value"
                          disabled={!profit}
                          onClick={() =>
                            profit && openField('Profit after tax', profit)
                          }
                        >
                          {formatDecimal(
                            profit?.value,
                            monetaryScale(basis.currency),
                            0
                          )}
                        </button>
                        <div className="metric-context">
                          <Status status={profit?.status ?? 'unavailable'} />
                          <YoY change={yoyFor('profit_after_tax')} />
                        </div>
                      </div>
                    </div>
                    {analysis ? (
                      <PerformanceChart
                        series={analysis.trends}
                        basis={basis}
                        period={period}
                        onPeriod={setPeriodChoice}
                      />
                    ) : (
                      <Empty>Loading historical series…</Empty>
                    )}
                  </section>
                  <section className="financial-section">
                    <SectionTitle
                      title="Financial position & earnings"
                      meta={moneyUnit(basis.currency)}
                    />
                    <div className="table-wrap">
                      <table className="financial-table">
                        <thead>
                          <tr>
                            <th scope="col">Reported line item</th>
                            <th scope="col" className="numeric">
                              {previous ? fiscalYear(previous) : 'Prior period'}
                            </th>
                            <th scope="col" className="numeric current-column">
                              {fiscalYear(period)}
                            </th>
                            <th scope="col">Source status</th>
                            <th scope="col">
                              <span className="sr-only">Evidence</span>
                            </th>
                          </tr>
                        </thead>
                        <tbody>
                          {fieldRows.map(([code, label]) => {
                            const current = field(code),
                              prior = previous
                                ? field(code, previous)
                                : undefined;
                            return (
                              <tr key={code}>
                                <th scope="row">{label}</th>
                                <td className="numeric muted">
                                  {formatDecimal(
                                    prior?.value,
                                    monetaryScale(basis.currency),
                                    0
                                  )}
                                </td>
                                <td className="numeric current-column">
                                  {formatDecimal(
                                    current?.value,
                                    monetaryScale(basis.currency),
                                    0
                                  )}
                                </td>
                                <td>
                                  {current ? (
                                    <Status status={current.status} />
                                  ) : (
                                    <Status status="unavailable" />
                                  )}
                                </td>
                                <td>
                                  <button
                                    className="table-source"
                                    disabled={!current}
                                    aria-label={`Source evidence for ${label}`}
                                    onClick={() =>
                                      current && openField(label, current)
                                    }
                                  >
                                    View <span>›</span>
                                  </button>
                                </td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>
                    <p className="footnote">
                      Rounded for display in {moneyUnit(basis.currency)}.
                      Original reported and normalized amounts are preserved in
                      source evidence.
                    </p>
                  </section>
                </div>
                <div className="secondary-column">
                  <section className="review-section">
                    <SectionTitle
                      title="Review priorities"
                      meta={analysis ? `${review.length} flagged` : undefined}
                    />
                    {analysis ? (
                      <>
                        <div className="review-counts">
                          <div>
                            <strong>{financialActive.length}</strong>
                            <span>Financial risk triggered</span>
                          </div>
                          <div>
                            <strong>{qualityTriggered}</strong>
                            <span>Data-quality warnings triggered</span>
                          </div>
                        </div>
                        {qualityTriggered === 0 && (
                          <p className="coverage-note">
                            Data completeness is unconfirmed.
                            {qualityActive.length > 0 &&
                              ` ${qualityActive.length} data-quality findings require review.`}
                          </p>
                        )}
                        <div className="review-list">
                          {review.length ? (
                            review
                              .slice(0, expanded ? undefined : 3)
                              .map((w) => (
                                <button
                                  className="review-row"
                                  key={w.id}
                                  onClick={() =>
                                    setDetail({
                                      label: `${human(w.result.signal_kind)} · ${w.result.rule_id}`,
                                      resultId: w.id,
                                      warning: w.result,
                                      observationIds:
                                        w.result.input_observation_ids,
                                    })
                                  }
                                >
                                  <span className="review-row-top">
                                    <span
                                      className={`severity ${w.result.severity ?? 'low'}`}
                                    >
                                      {human(
                                        w.result.severity ?? w.result.status
                                      )}
                                    </span>
                                    <span className="rule-id">
                                      {w.result.rule_id}
                                    </span>
                                    <span className="row-arrow">›</span>
                                  </span>
                                  <strong>{human(w.result.category)}</strong>
                                  <span className="review-explanation">
                                    {w.result.explanation}
                                  </span>
                                </button>
                              ))
                          ) : (
                            <Empty>
                              No triggered or review-required warning for this
                              basis and period.
                            </Empty>
                          )}
                        </div>
                        {review.length > 3 && (
                          <button
                            className="text-button expand-button"
                            onClick={() => setExpanded((v) => !v)}
                          >
                            {expanded
                              ? 'Show fewer findings'
                              : `View all ${review.length} findings`}
                          </button>
                        )}
                        <p className="footnote">
                          Configurable screening signals. Review the evidence
                          before drawing a credit conclusion.
                        </p>
                      </>
                    ) : (
                      <Empty>Loading screening results…</Empty>
                    )}
                  </section>
                  <section className="ratio-section">
                    <SectionTitle
                      title="Selected ratios"
                      meta={fiscalYear(period)}
                    />
                    {analysis ? (
                      <>
                        <table className="ratio-table">
                          <thead>
                            <tr>
                              <th>Metric</th>
                              <th className="numeric">Result</th>
                              <th>Quality</th>
                            </tr>
                          </thead>
                          <tbody>
                            {ratioRows.map(([code, label]) => {
                              const item = analysis.ratios.find(
                                (r) => r.result.metric_code === code
                              );
                              return (
                                <tr key={code}>
                                  <th>
                                    <button
                                      disabled={!item}
                                      className="ratio-link"
                                      onClick={() =>
                                        item &&
                                        setDetail({
                                          label,
                                          resultId: item.id,
                                          observationIds:
                                            item.result.input_observation_ids,
                                        })
                                      }
                                    >
                                      {label}
                                    </button>
                                  </th>
                                  <td className="numeric">
                                    {item
                                      ? formatRatio(
                                          item.result.value,
                                          item.result.unit
                                        )
                                      : '—'}
                                  </td>
                                  <td>
                                    {item ? (
                                      <Status
                                        status={
                                          item.result.value === null
                                            ? item.result.status
                                            : item.result.data_quality
                                        }
                                      />
                                    ) : (
                                      <Status status="unavailable" />
                                    )}
                                  </td>
                                </tr>
                              );
                            })}
                          </tbody>
                        </table>
                        <div className="validation-summary">
                          <h3>Accounting reconciliation</h3>
                          <div className="validation-counts">
                            {validationCounts.map((v) => (
                              <div key={v.status}>
                                <strong>{v.count}</strong>
                                <Status status={v.status} />
                              </div>
                            ))}
                          </div>
                          <p className="footnote">
                            {analysis.validations.length} checks for the
                            selected reporting period.
                          </p>
                        </div>
                      </>
                    ) : (
                      <Empty>Loading analytical results…</Empty>
                    )}
                  </section>
                </div>
              </div>
            )}
          </>
        )}
        {view !== 'advisory' && view !== 'portfolio' && <footer className="workspace-footer">
          <span>
            BankRisk <span>·</span> Financial research workspace
          </span>
          <span>
            {run
              ? `Analysis recorded ${dateLabel(run.created_at)}`
              : 'No analysis selected'}
          </span>
        </footer>}
      </main>
      {detail && (
        <EvidenceDrawer
          key={detail.resultId ?? detail.field?.key.code ?? detail.label}
          target={detail}
          runId={runId}
          onClose={closeDetail}
        />
      )}
    </>
  );
}

function ResearchView({
  view,
  context,
  groups,
  periods,
}: {
  view: View;
  context: ResearchContext;
  groups: Statement[];
  periods: string[];
}) {
  switch (view) {
    case 'statements':
      return (
        <StatementsView context={context} groups={groups} periods={periods} />
      );
    case 'ratios':
      return <RatiosView context={context} />;
    case 'working-capital':
      return <WorkingCapitalView context={context} groups={groups} />;
    case 'trends':
      return <TrendsView context={context} periods={periods} />;
    case 'validation':
      return <ValidationView context={context} />;
    case 'risk':
      return <RiskView context={context} />;
    case 'peers':
      return <PeerView context={context} />;
    default:
      return null;
  }
}

function App() {
  const [user, setUser] = useState<User | null | undefined>(undefined);
  const [connectionError, setConnectionError] = useState('');
  const [attempt, retry] = useState(0);
  const logout = useCallback(() => setUser(null), []);
  useEffect(() => {
    const controller = new AbortController();
    setConnectionError('');
    initialUser(controller.signal)
      .then((identity) => {
        if (!controller.signal.aborted) setUser(identity);
      })
      .catch((e) => {
        if (controller.signal.aborted) return;
        if (e instanceof ApiError && e.status === 401) setUser(null);
        else
          setConnectionError(
            'The BankRisk API is unavailable. Check that it is running on port 8000.'
          );
      });
    return () => controller.abort();
  }, [attempt]);
  if (connectionError)
    return (
      <main className="signin">
        <Brand />
        <div className="signin-panel">
          <p role="alert">{connectionError}</p>
          <button
            className="primary-button"
            onClick={() => retry((n) => n + 1)}
          >
            Retry
          </button>
        </div>
      </main>
    );
  if (user === undefined)
    return (
      <main className="signin">
        <Brand />
        <Empty>Connecting to BankRisk…</Empty>
      </main>
    );
  return user ? (
    <Workspace user={user} onSignOut={logout} onUnauthenticated={logout} />
  ) : (
    <SignIn onSignIn={setUser} />
  );
}

createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>
);
