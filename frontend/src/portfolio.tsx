import { useEffect, useRef, useState } from 'react';
import type { User } from './api';
import { dateLabel, human } from './format';
import { portfolioApi } from './portfolio-api';
import type {
  CandidateFeasibility,
  MonetaryBasis,
  OptimizationResult,
  PortfolioConfigWrite,
  PortfolioResult,
  PortfolioSlice,
  RunKind,
  Snapshot,
} from './portfolio-api';
import {
  canWritePortfolio,
  isStalePortfolioRun,
  KIND_LABELS,
  pendingJob,
  portfolioMoney,
  portfolioPercent,
  portfolioUnitLabel,
  portfolioVersionCaption,
} from './portfolio-format';
import { PortfolioConfigForm } from './portfolio-form';
import { PortfolioMemoView } from './portfolio-memo';
import {
  PortfolioConcentrationView,
  PortfolioOptimizationView,
  PortfolioOverviewView,
  PortfolioStressView,
} from './portfolio-views';
import './portfolio.css';

type TabId = 'overview' | 'ledger' | 'concentration' | 'stress' | 'optimization' | 'memorandum';
type Resource<T> = { key: string; data?: T; error?: string };

const TABS: [TabId, string][] = [
  ['overview', 'Overview'],
  ['ledger', 'Ledger & config'],
  ['concentration', 'Concentration'],
  ['stress', 'Stress testing'],
  ['optimization', 'Optimization'],
  ['memorandum', 'Memorandum'],
];

const message = (error: unknown) =>
  error instanceof Error ? error.message : 'Unable to complete the request.';

function useResource<T>(key: string, load: (signal: AbortSignal) => Promise<T>) {
  const [result, setResult] = useState<Resource<T>>({ key: '' });
  useEffect(() => {
    if (!key) return;
    const controller = new AbortController();
    load(controller.signal)
      .then((data) => {
        if (!controller.signal.aborted) setResult({ key, data });
      })
      .catch((err) => {
        if (!controller.signal.aborted) setResult({ key, error: message(err) });
      });
    return () => controller.abort();
  }, [key]);
  return result.key === key ? result : { key };
}

function extractExposureResult(run: Awaited<ReturnType<typeof portfolioApi.run>> | undefined): PortfolioResult | PortfolioSlice | null {
  if (!run?.result) return null;
  if (run.kind === 'assessment') return run.result as unknown as PortfolioResult;
  if (run.kind === 'stress' || run.kind === 'sensitivity') {
    const baseline = (run.result as { baseline?: { portfolio?: PortfolioResult } }).baseline;
    return baseline?.portfolio ?? null;
  }
  if (run.kind === 'optimization') {
    return (run.result as unknown as OptimizationResult).existing ?? null;
  }
  return null;
}

function sliceBasisOf(
  run: Awaited<ReturnType<typeof portfolioApi.run>> | undefined,
  exposureResult: PortfolioResult | PortfolioSlice | null,
  versionHeader: { currency: string; amount_unit: string } | undefined,
  fallbackFacilityMoney?: MonetaryBasis
): MonetaryBasis {
  if (exposureResult) {
    if ('money' in exposureResult && exposureResult.money) return exposureResult.money;
    if ('native' in exposureResult) {
      const s = exposureResult.pro_forma ?? exposureResult.converted[0] ?? exposureResult.native[0];
      if (s?.money) return s.money;
    }
  }
  if (run?.kind === 'optimization') {
    const existing = (run.result as unknown as OptimizationResult | null)?.existing;
    if (existing?.money) return existing.money;
  }
  if (fallbackFacilityMoney?.currency && fallbackFacilityMoney?.scale) {
    return fallbackFacilityMoney;
  }
  return {
    currency: versionHeader?.currency ?? 'INR',
    scale: versionHeader?.amount_unit || 'units',
  };
}

export function PortfolioWorkspace({ user }: { user: User }) {
  const [tab, setTab] = useState<TabId>('overview');
  const [configChoice, setConfigChoice] = useState('');
  const [versionChoice, setVersionChoice] = useState(0);
  const [runChoice, setRunChoice] = useState('');
  const [creating, setCreating] = useState(false);
  const [revision, refresh] = useState(0);
  const [tick, poll] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [drawerFacility, setDrawerFacility] = useState<string | null>(null);
  const [showEvidence, setShowEvidence] = useState(false);
  const [candFilter, setCandFilter] = useState<CandidateFeasibility | ''>('');
  const [candPage, setCandPage] = useState(0);
  const [runKind, setRunKind] = useState<RunKind>('assessment');
  const [execJson, setExecJson] = useState('');
  const [showExecJson, setShowExecJson] = useState(false);
  const handled = useRef(new Set<string>());
  const pageSize = 10;

  const configs = useResource(`configs:${revision}`, (s) => portfolioApi.configs(s));
  const config = configs.data?.find((c) => c.id === configChoice) ?? configs.data?.[0];
  const configId = config?.id ?? '';
  const canEdit = canWritePortfolio(user.role, config?.owner_id ?? null, user.id);

  const versions = useResource(configId ? `vers:${configId}:${revision}` : '', (s) => portfolioApi.versions(configId, s));
  const versionHeader = versions.data?.find((v) => v.version === versionChoice) ?? versions.data?.[0];
  const selectedVersionNum = versionHeader?.version ?? 0;

  const versionDetail = useResource(
    configId && selectedVersionNum ? `vdetail:${configId}:${selectedVersionNum}:${revision}` : '',
    (s) => portfolioApi.version(configId, selectedVersionNum, s)
  );
  const readiness = useResource(
    configId && selectedVersionNum ? `ready:${configId}:${selectedVersionNum}:${revision}` : '',
    (s) => portfolioApi.readiness(configId, selectedVersionNum, s)
  );

  const runs = useResource(configId ? `runs:${configId}:${revision}` : '', (s) => portfolioApi.runs(configId, {}, s));
  const runHeader = runs.data?.find((r) => r.id === runChoice) ?? runs.data?.[0];
  const runId = runHeader?.id ?? '';

  const runDetail = useResource(
    configId && runId ? `run:${configId}:${runId}` : '',
    (s) => portfolioApi.run(configId, runId, true, s)
  );
  const scenariosRes = useResource(
    configId && runId && (runHeader?.kind === 'stress' || runHeader?.kind === 'sensitivity')
      ? `sc:${configId}:${runId}`
      : '',
    (s) => portfolioApi.scenarios(configId, runId, {}, s)
  );
  const paretoRes = useResource(
    configId && runId && runHeader?.kind === 'optimization' ? `par:${configId}:${runId}` : '',
    (s) => portfolioApi.pareto(configId, runId, s)
  );
  const candidatesRes = useResource(
    configId && runId && runHeader?.kind === 'optimization'
      ? `cand:${configId}:${runId}:${candFilter}:${candPage}`
      : '',
    (s) =>
      portfolioApi.candidates(
        configId,
        runId,
        {
          feasibility: candFilter || undefined,
          limit: pageSize,
          offset: candPage * pageSize,
        },
        s
      )
  );
  const evidenceRes = useResource(
    configId && showEvidence ? `ev:${configId}:${selectedVersionNum}:${runId}` : '',
    (s) =>
      portfolioApi.evidence(
        configId,
        { version: selectedVersionNum || undefined, run_id: runId || undefined },
        s
      )
  );

  const jobs = useResource(configId ? `jobs:${revision}:${tick}` : '', (s) => portfolioApi.jobs(s));
  const activeJob = jobs.data?.items.find(
    (j) => j.job_type === 'portfolio_run' && j.payload_json?.config_id === configId
  );
  const jobId = activeJob?.id ?? '';
  const jobStatus = activeJob?.status;

  useEffect(() => {
    if (!jobId || !pendingJob(jobStatus)) return;
    const timer = window.setTimeout(() => poll((v) => v + 1), 1250);
    return () => window.clearTimeout(timer);
  }, [jobId, jobStatus, tick]);

  useEffect(() => {
    const newRunId = activeJob?.result_json?.portfolio_run_id;
    if (!newRunId || !jobId || handled.current.has(jobId)) return;
    handled.current.add(jobId);
    setRunChoice(newRunId);
    refresh((v) => v + 1);
  }, [activeJob, jobId]);

  useEffect(() => {
    setCandFilter('');
    setCandPage(0);
    setDrawerFacility(null);
  }, [runId]);

  const rawPortfolio = (versionDetail.data?.portfolio ?? {}) as { facilities?: { money?: MonetaryBasis }[]; valuation_date?: string };
  const exposureResult = extractExposureResult(runDetail.data);
  const optResult = runDetail.data?.kind === 'optimization' ? (runDetail.data.result as unknown as OptimizationResult) : null;
  const basis = sliceBasisOf(runDetail.data, exposureResult, versionHeader, rawPortfolio.facilities?.[0]?.money);
  const displayedVersionNum =
    versions.data?.find((v) => v.id === runHeader?.config_version_id)?.version ?? null;
  const executingVersionNum = activeJob?.payload_json?.version ?? null;
  const vCaption = portfolioVersionCaption(selectedVersionNum || null, executingVersionNum, displayedVersionNum);
  const stale = isStalePortfolioRun(runHeader, versionHeader?.id);

  async function act(work: () => Promise<void>) {
    setBusy(true);
    setError('');
    try {
      await work();
    } catch (err) {
      setError(message(err));
    } finally {
      setBusy(false);
    }
  }

  async function submitRun() {
    if (!configId || !selectedVersionNum) return;
    await act(async () => {
      let execution: Snapshot = { kind: runKind };
      if (showExecJson && execJson.trim()) {
        execution = JSON.parse(execJson) as Snapshot;
      }
      const receipt = await portfolioApi.submit(configId, {
        version: selectedVersionNum,
        execution,
      });
      handled.current.delete(receipt.job_id);
      poll((v) => v + 1);
      refresh((v) => v + 1);
    });
  }

  async function handleSaveConfig(payload: PortfolioConfigWrite) {
    await act(async () => {
      if (creating || !configId) {
        const created = await portfolioApi.create(payload);
        setCreating(false);
        setConfigChoice(created.id);
        setVersionChoice(created.current_version);
        setRunChoice('');
      } else {
        const next = await portfolioApi.append(configId, payload);
        setVersionChoice(next.version);
      }
      refresh((v) => v + 1);
      setTab('overview');
    });
  }

  const facilityRow =
    drawerFacility && exposureResult && 'native' in exposureResult
      ? (exposureResult.pro_forma ?? exposureResult.converted[0] ?? exposureResult.native[0])?.facilities.find(
          (f) => f.facility.facility_id === drawerFacility
        )
      : drawerFacility && exposureResult && 'facilities' in exposureResult
        ? exposureResult.facilities.find((f) => f.facility.facility_id === drawerFacility)
        : undefined;

  return (
    <div className="pf-shell">
      <div className="pf-header">
        <div className="pf-header-title">
          <h1>{config?.name ?? 'Portfolio risk & simulation'}</h1>
          <span className="pf-meta">
            {config
              ? `Private portfolio · ${portfolioUnitLabel(basis)}${rawPortfolio.valuation_date ? ` · As of ${dateLabel(rawPortfolio.valuation_date)}` : ''}`
              : 'Owner-and-administrator-private workspace'}
          </span>
        </div>
        <div className="pf-version-strip">
          <span>Editing:<strong>{vCaption.editing}</strong></span>
          <span>Queued:<strong>{vCaption.executing}</strong></span>
          <span>Displayed run:<strong>{vCaption.results}</strong></span>
          {!canEdit && <span className="pf-readonly-tag">Read-only</span>}
        </div>
      </div>

      <div className="pf-toolbar" role="region" aria-label="Portfolio selection">
        <label>
          Portfolio
          <select
            aria-label="Portfolio"
            value={configId}
            onChange={(e) => {
              setConfigChoice(e.target.value);
              setVersionChoice(0);
              setRunChoice('');
              setCreating(false);
            }}
          >
            {!configs.data?.length && <option value="">No private portfolios</option>}
            {configs.data?.map((c) => (
              <option key={c.id} value={c.id}>{c.name} (v{c.current_version})</option>
            ))}
          </select>
        </label>

        <label>
          Config version
          <select
            aria-label="Config version"
            value={selectedVersionNum || ''}
            onChange={(e) => setVersionChoice(Number(e.target.value))}
            disabled={!versions.data?.length}
          >
            {!versions.data?.length && <option value="">—</option>}
            {versions.data?.map((v) => (
              <option key={v.id} value={v.version}>
                v{v.version} · {dateLabel(v.valuation_date)}
              </option>
            ))}
          </select>
        </label>

        <label>
          Displayed completed run
          <select
            aria-label="Completed run"
            value={runId}
            onChange={(e) => setRunChoice(e.target.value)}
            disabled={!runs.data?.length}
          >
            {!runs.data?.length && <option value="">No completed runs</option>}
            {runs.data?.map((r) => {
              const vnum = versions.data?.find((v) => v.id === r.config_version_id)?.version;
              return (
                <option key={r.id} value={r.id}>
                  {KIND_LABELS[r.kind]} · {vnum ? `v${vnum}` : '—'} · {r.id.slice(0, 6)} · {human(r.status)}
                </option>
              );
            })}
          </select>
        </label>

        <div className="pf-toolbar-actions">
          {canWritePortfolio(user.role, null, user.id) && (
            <button
              type="button"
              className="pf-btn"
              onClick={() => { setCreating(true); setTab('ledger'); }}
            >
              New portfolio
            </button>
          )}
          {configId && (
            <button type="button" className="pf-btn" onClick={() => setShowEvidence((v) => !v)}>
              {showEvidence ? 'Hide evidence' : 'Evidence'}
            </button>
          )}
          {configId && canEdit && (
            <>
              <select
                aria-label="Execution kind"
                value={runKind}
                onChange={(e) => setRunKind(e.target.value as RunKind)}
                style={{ width: 155 }}
              >
                <option value="assessment">Run assessment</option>
                <option value="stress">Run stress test</option>
                <option value="optimization">Run optimization</option>
              </select>
              <button
                type="button"
                className="pf-btn"
                onClick={() => setShowExecJson((v) => !v)}
                title="Configure stress scenarios or optimization options JSON"
              >
                {showExecJson ? 'Hide options' : 'Options'}
              </button>
              <button type="button" className="pf-btn pf-btn-primary" disabled={busy} onClick={submitRun}>
                Execute v{selectedVersionNum}
              </button>
            </>
          )}
        </div>
      </div>

      {showExecJson && canEdit && (
        <div className="pf-form">
          <label>
            Execution options JSON (leave empty for default assessment; supply scenarios/options for stress or optimization)
            <textarea
              rows={5}
              value={execJson}
              placeholder={JSON.stringify({ kind: runKind }, null, 2)}
              onChange={(e) => setExecJson(e.target.value)}
            />
          </label>
        </div>
      )}

      {error && <div className="pf-banner pf-banner-error" role="alert">{error}</div>}
      {configs.error && <div className="pf-banner pf-banner-error" role="alert">{configs.error}</div>}

      {activeJob && (
        <div className={`pf-banner ${activeJob.status === 'failed' ? 'pf-banner-error' : ''}`} role="status">
          <strong>Job {human(activeJob.status)} ({activeJob.progress}%):</strong>
          <span>
            Pinned to v{executingVersionNum ?? '?'} · {human(activeJob.payload_json?.kind ?? 'portfolio_run')}
            {activeJob.error_message ? ` — ${activeJob.error_message}` : ''}
          </span>
          {canEdit && pendingJob(activeJob.status) && (
            <button type="button" className="pf-btn" onClick={() => act(() => portfolioApi.cancel(activeJob.id).then(() => { poll((v) => v + 1); refresh((v) => v + 1); }))}>
              Cancel
            </button>
          )}
          {canEdit && activeJob.status === 'failed' && (
            <button type="button" className="pf-btn" onClick={() => act(() => portfolioApi.retry(activeJob.id).then(() => { poll((v) => v + 1); refresh((v) => v + 1); }))}>
              Retry
            </button>
          )}
        </div>
      )}

      {stale && (
        <div className="pf-banner pf-banner-warn" role="status">
          <strong>Version difference:</strong>
          <span>
            Editing/viewing <strong>{vCaption.editing}</strong>, while displayed results are permanently bound to immutable run <strong>{vCaption.results}</strong>. Re-execute to evaluate the newer version.
          </span>
        </div>
      )}

      <nav className="pf-tabs" aria-label="Portfolio views">
        {TABS.map(([id, label]) => (
          <button
            key={id}
            type="button"
            className={tab === id ? 'is-active' : undefined}
            aria-current={tab === id ? 'page' : undefined}
            onClick={() => setTab(id)}
          >
            {label}
          </button>
        ))}
      </nav>

      {creating || (!configs.data?.length && !configs.error && configs.data !== undefined) ? (
        canWritePortfolio(user.role, null, user.id) ? (
          <PortfolioConfigForm
            mode="new"
            canEdit
            busy={busy}
            onSave={handleSaveConfig}
            onCancel={configs.data?.length ? () => setCreating(false) : undefined}
          />
        ) : (
          <p className="pf-note">No private portfolios are owned by your account. Portfolio records are private to their owners and administrators.</p>
        )
      ) : tab === 'ledger' ? (
        <PortfolioConfigForm
          key={`${configId}:${selectedVersionNum}:${revision}`}
          mode="edit"
          initialName={config?.name}
          version={versionDetail.data}
          readiness={readiness.data}
          canEdit={canEdit}
          busy={busy}
          onSave={handleSaveConfig}
        />
      ) : tab === 'overview' ? (
        exposureResult ? (
          <PortfolioOverviewView result={exposureResult} onSelectFacility={setDrawerFacility} />
        ) : (
          <p className="pf-note">
            {runs.data?.length === 0
              ? 'No completed runs for this portfolio yet. Click Execute to run a deterministic assessment.'
              : 'Loading portfolio assessment…'}
          </p>
        )
      ) : tab === 'concentration' ? (
        exposureResult ? (
          <PortfolioConcentrationView result={exposureResult} />
        ) : (
          <p className="pf-note">Select or execute a run to inspect concentration and maturity buckets.</p>
        )
      ) : tab === 'stress' ? (
        <PortfolioStressView
          baseline={scenariosRes.data?.baseline ?? null}
          scenarios={scenariosRes.data?.scenarios ?? []}
          rankings={scenariosRes.data?.rankings ?? []}
          basis={basis}
        />
      ) : tab === 'optimization' ? (
        runDetail.data === undefined && runId ? (
          <p className="pf-note">Loading optimization results…</p>
        ) : (
          <PortfolioOptimizationView
            key={runDetail.data?.id}
            optResult={optResult}
            candidates={candidatesRes.data?.items ?? []}
            candidateTotal={candidatesRes.data?.total ?? 0}
            filter={candFilter}
            onFilter={setCandFilter}
            page={candPage}
            pageSize={pageSize}
            onPage={setCandPage}
            frontiers={paretoRes.data?.frontiers ?? optResult?.frontiers ?? []}
            basis={basis}
          />
        )
      ) : tab === 'memorandum' ? (
        config && runDetail.data && versionHeader ? (
          <PortfolioMemoView
            config={config}
            run={runDetail.data}
            versionNumber={displayedVersionNum ?? versionHeader.version}
            configSha256={
              versions.data?.find((v) => v.id === runHeader?.config_version_id)?.config_sha256 ??
              versionHeader.config_sha256
            }
            scenarios={scenariosRes.data?.scenarios ?? []}
            frontiers={paretoRes.data?.frontiers ?? optResult?.frontiers ?? []}
            basis={basis}
          />
        ) : (
          <p className="pf-note">Select a completed run to generate the A4 Portfolio Risk Memorandum.</p>
        )
      ) : null}

      {facilityRow && (
        <aside className="pf-form pf-no-print" aria-label={`Facility ${facilityRow.facility.facility_id} evidence`}>
          <div className="pf-section-head">
            <h3>Facility evidence: {facilityRow.facility.facility_id}</h3>
            <button type="button" className="pf-btn" onClick={() => setDrawerFacility(null)}>Close</button>
          </div>
          <dl className="pf-kv">
            <div><dt>Borrower</dt><dd>{facilityRow.facility.borrower_id}</dd></div>
            <div><dt>Classification</dt><dd>{human(facilityRow.facility.kind)}</dd></div>
            <div><dt>Committed / Outstanding / Undrawn</dt><dd>{portfolioMoney(facilityRow.exposure.committed, basis)} / {portfolioMoney(facilityRow.exposure.outstanding, basis)} / {portfolioMoney(facilityRow.exposure.undrawn, basis)}</dd></div>
            <div><dt>EAD</dt><dd>{portfolioMoney(facilityRow.exposure.ead, basis)}</dd></div>
            <div><dt>PD / LGD</dt><dd>{portfolioPercent(facilityRow.pd, 2)} / {portfolioPercent(facilityRow.lgd, 2)}</dd></div>
            <div><dt>Expected loss</dt><dd>{portfolioMoney(facilityRow.expected_loss, basis)}</dd></div>
            <div><dt>Collateral recovery</dt><dd>{portfolioMoney(facilityRow.collateral_recovery, basis)}</dd></div>
            <div><dt>Provenance</dt><dd>{facilityRow.facility.provenance}</dd></div>
            {facilityRow.missing.length > 0 && (
              <div><dt>Missing evidence</dt><dd>{facilityRow.missing.join(', ')}</dd></div>
            )}
          </dl>
        </aside>
      )}

      {showEvidence && evidenceRes.data && (
        <aside className="pf-form pf-no-print" aria-label="Portfolio source evidence">
          <div className="pf-section-head">
            <h3>Redacted source lineage (v{evidenceRes.data.version})</h3>
            <button type="button" className="pf-btn" onClick={() => setShowEvidence(false)}>Close</button>
          </div>
          <pre style={{ margin: 0, maxHeight: 260, overflow: 'auto', fontSize: 10.5 }}>
            {JSON.stringify(evidenceRes.data.evidence, null, 2)}
          </pre>
        </aside>
      )}
    </div>
  );
}
