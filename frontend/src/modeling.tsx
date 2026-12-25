import { useCallback, useEffect, useMemo, useState } from 'react';
import type { Basis, Company, Decimal, User } from './api';
import { Empty, Status } from './components';
import {
  appendConfigVersion,
  cancelJob,
  createForecastConfig,
  getConfigReadiness,
  getConfigVersions,
  getJobStatus,
  getRunFunding,
  getRunReconciliation,
  getRunSensitivity,
  getRunStatements,
  getRunValuationReadiness,
  listForecastConfigs,
  listForecastRuns,
  listValuationRuns,
  modelingHeatTone,
  provenanceTag,
  retryJob,
  submitForecastRun,
  submitValuationRun,
} from './forecasts-api';
import type {
  ForecastConfig,
  ForecastConfigVersion,
  ForecastModel,
  ForecastReadiness,
  ForecastRunSummary,
  ForecastSensitivityData,
  FundingData,
  JobStatusInfo,
  ProvenanceInput,
  ValuationRun,
} from './forecasts-api';
import {
  dateLabel,
  displayAssumptionValue,
  fiscalYear,
  formatDecimal,
  human,
  monetaryScale,
  moneyUnit,
} from './format';
import { ResearchTitle, Segments } from './research';

type SubTab = 'setup' | 'projections' | 'scenarios' | 'financing' | 'valuation';

const SUB_TABS = [
  ['setup', 'Forecast setup'],
  ['projections', 'Projected statements'],
  ['scenarios', 'Scenarios & sensitivity'],
  ['financing', 'Financing'],
  ['valuation', 'Valuation'],
] as const;

const IS_ROWS = [
  ['revenue', 'Revenue from operations'],
  ['operating_expenses_before_depreciation', 'OpEx before depreciation'],
  ['cost_of_sales', 'Cost of sales (allocated)'],
  ['other_operating_expenses', 'Other operating expenses'],
  ['depreciation', 'Depreciation (PPE schedule)'],
  ['operating_profit', 'Operating profit (EBIT)'],
  ['interest', 'Interest expense'],
  ['pretax_profit', 'Profit before tax'],
  ['taxes', 'Income tax'],
  ['net_income', 'Net income'],
] as const;

const BS_ROWS = [
  ['cash', 'Cash & equivalents (pre-funding)'],
  ['receivables', 'Trade receivables'],
  ['inventory', 'Inventories'],
  ['fixed_assets', 'Property, plant & equipment'],
  ['other_assets', 'Other assets (static residual)'],
  ['total_assets', 'Total assets'],
  ['payables', 'Trade payables'],
  ['debt', 'Interest-bearing debt'],
  ['other_liabilities', 'Other liabilities (static residual)'],
  ['total_liabilities', 'Total liabilities'],
  ['retained_earnings', 'Retained earnings'],
  ['other_equity', 'Other equity (static residual)'],
  ['total_equity', 'Total equity'],
] as const;

const CF_ROWS = [
  ['opening_cash', 'Opening cash'],
  ['operating', 'Operating cash flow (CFO)'],
  ['investing', 'Investing cash flow (CFI)'],
  ['financing', 'Financing cash flow (CFF)'],
  ['net_movement', 'Net cash movement'],
  ['closing_cash', 'Closing cash (pre-funding)'],
] as const;

function fmtMoney(value: Decimal | undefined, currency: string, digits = 1) {
  return formatDecimal(value ?? null, monetaryScale(currency), digits);
}

function fmtPct(value: Decimal | undefined) {
  if (value == null) return '—';
  return `${formatDecimal(value, -2, 2)}%`;
}

export function ModelingView({
  company,
  user,
  basis,
  period,
  analysisRunId,
}: {
  company: Company | undefined;
  user: User;
  basis: Basis | null;
  period: string;
  analysisRunId: string;
}) {
  const canEdit = user.role === 'analyst' || user.role === 'admin';
  const [tab, setTab] = useState<SubTab>('setup');
  const [configs, setConfigs] = useState<ForecastConfig[]>([]);
  const [configId, setConfigId] = useState('');
  const [versions, setVersions] = useState<ForecastConfigVersion[]>([]);
  const [readiness, setReadiness] = useState<ForecastReadiness | null>(null);
  const [runs, setRuns] = useState<ForecastRunSummary[]>([]);
  const [runId, setRunId] = useState('');
  const [scenarioName, setScenarioName] = useState('');
  const [model, setModel] = useState<ForecastModel | null>(null);
  const [funding, setFunding] = useState<FundingData | null>(null);
  const [fcSens, setFcSens] = useState<ForecastSensitivityData | null>(null);
  const [reconChecks, setReconChecks] = useState<
    Array<{ end: string; status: string; checks: Record<string, Decimal> }>
  >([]);
  const [valReady, setValReady] = useState<ValuationRun['readiness'] | null>(null);
  const [valRuns, setValRuns] = useState<ValuationRun[]>([]);
  const [valRunId, setValRunId] = useState('');
  const [disclosures, setDisclosures] = useState<string[]>([]);
  const [activeJob, setActiveJob] = useState<JobStatusInfo | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [evidenceNote, setEvidenceNote] = useState<ProvenanceInput | null>(null);

  // Editable draft controls for analyst/admin
  const [newName, setNewName] = useState('');
  const [horizon, setHorizon] = useState(3);
  const [useSuggestions, setUseSuggestions] = useState(true);
  const [selectedVersionNum, setSelectedVersionNum] = useState<number | null>(null);
  const [growthFocused, setGrowthFocused] = useState(false);
  const [changeReason, setChangeReason] = useState('Assumption revision');
  const [draftGrowth, setDraftGrowth] = useState('0.03');
  const [draftMargin, setDraftMargin] = useState('0.20');
  const [draftTax, setDraftTax] = useState('0.25');
  const [draftCapex, setDraftCapex] = useState('0.02');
  const [draftInterest, setDraftInterest] = useState('0.08');
  const [draftPayout, setDraftPayout] = useState('0.40');
  const [sensAssumption, setSensAssumption] = useState('operating_margin_before_depreciation');
  const [sensOutcome, setSensOutcome] = useState('closing_cash');
  const [sensStart, setSensStart] = useState('0.16');
  const [sensStop, setSensStop] = useState('0.24');
  const [sensStep, setSensStep] = useState('0.02');
  const [waccEqWeight, setWaccEqWeight] = useState('0.80');
  const [waccDebtWeight, setWaccDebtWeight] = useState('0.20');
  const [waccKe, setWaccKe] = useState('0.12');
  const [waccKd, setWaccKd] = useState('0.0828');
  const [waccTax, setWaccTax] = useState('0.2445');
  const [termMethod, setTermMethod] = useState<'perpetual_growth' | 'exit_multiple'>(
    'perpetual_growth'
  );
  const [termGrowth, setTermGrowth] = useState('0.04');
  const [termMultiple, setTermMultiple] = useState('10');
  const [compJson, setCompJson] = useState('');

  const currency =
    configs.find((c) => c.id === configId)?.currency ??
    basis?.currency ??
    company?.reporting_currency ??
    'INR';

  const loadConfigs = useCallback(async () => {
    if (!company) return;
    try {
      const page = await listForecastConfigs(company.id);
      setConfigs(page.items);
      if (!configId && page.items[0]) setConfigId(page.items[0].id);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Unable to load configurations');
    }
  }, [company, configId]);

  useEffect(() => {
    loadConfigs();
  }, [loadConfigs]);

  const loadConfigDetails = useCallback(async (cid: string) => {
    if (!cid) return;
    setError('');
    try {
      const [vers, ready, runPage] = await Promise.all([
        getConfigVersions(cid),
        getConfigReadiness(cid),
        listForecastRuns(cid),
      ]);
      setVersions(vers);
      setReadiness(ready);
      setDisclosures(ready.disclosures);
      setRuns(runPage.items);
      setRunId((prev) =>
        runPage.items.some((r) => r.id === prev)
          ? prev
          : (runPage.items[0]?.id ?? '')
      );
      const latest = vers[vers.length - 1];
      const y0 = latest?.annual_assumptions[0];
      if (y0?.revenue_growth?.value != null) setDraftGrowth(y0.revenue_growth.value);
      if (y0?.operating_margin_before_depreciation?.value != null)
        setDraftMargin(y0.operating_margin_before_depreciation.value);
      if (y0?.tax_rate?.value != null) setDraftTax(y0.tax_rate.value);
      if (y0?.capex_share?.value != null) setDraftCapex(y0.capex_share.value);
      if (y0?.interest_rate?.value != null) setDraftInterest(y0.interest_rate.value);
      if (y0?.dividend_payout?.value != null)
        setDraftPayout(y0.dividend_payout.value);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed loading configuration');
    }
  }, []);

  useEffect(() => {
    if (configId) loadConfigDetails(configId);
  }, [configId, loadConfigDetails]);

  const selectedRun = useMemo(
    () => runs.find((r) => r.id === runId),
    [runs, runId]
  );

  useEffect(() => {
    if (!selectedRun) {
      setScenarioName('');
      return;
    }
    if (!selectedRun.scenarios.some((s) => s.scenario_name === scenarioName)) {
      const base =
        selectedRun.scenarios.find((s) => s.scenario_kind === 'base') ??
        selectedRun.scenarios[0];
      setScenarioName(base?.scenario_name ?? '');
    }
  }, [selectedRun, scenarioName]);

  const loadRunData = useCallback(async (rid: string, scen: string) => {
    if (!rid) return;
    try {
      const [stmt, fund, sens, recon, vr] = await Promise.all([
        getRunStatements(rid, scen || undefined),
        getRunFunding(rid, scen || undefined),
        getRunSensitivity(rid, scen || undefined),
        getRunReconciliation(rid, scen || undefined),
        getRunValuationReadiness(rid, scen || undefined),
      ]);
      setModel(stmt.forecast);
      setFunding(fund.funding);
      setFcSens(sens.sensitivity);
      setReconChecks(recon.reconciliations);
      setValReady(vr.readiness);
      setDisclosures(stmt.disclosures);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed loading forecast outputs');
    }
  }, []);

  useEffect(() => {
    if (runId && scenarioName) loadRunData(runId, scenarioName);
  }, [runId, scenarioName, loadRunData]);

  const loadValuations = useCallback(async () => {
    if (!company) return;
    try {
      const page = await listValuationRuns(company.id, runId || undefined);
      setValRuns(page.items);
      setValRunId((prev) =>
        page.items.some((v) => v.id === prev) ? prev : (page.items[0]?.id ?? '')
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed loading valuations');
    }
  }, [company, runId]);

  useEffect(() => {
    loadValuations();
  }, [loadValuations]);

  // Poll active persistent worker job
  useEffect(() => {
    if (
      !activeJob ||
      ['completed', 'failed', 'cancelled'].includes(activeJob.status)
    )
      return;
    const timer = window.setInterval(async () => {
      try {
        const next = await getJobStatus(activeJob.id);
        setActiveJob(next);
        if (next.status === 'completed') {
          setNotice(`${human(next.job_type)} completed.`);
          if (configId) await loadConfigDetails(configId);
          if (next.result_json?.forecast_run_id)
            setRunId(next.result_json.forecast_run_id);
          await loadValuations();
          if (next.result_json?.valuation_run_id)
            setValRunId(next.result_json.valuation_run_id);
        }
      } catch (e) {
        setError(e instanceof Error ? e.message : 'Job polling error');
      }
    }, 1500);
    return () => window.clearInterval(timer);
  }, [activeJob, configId, loadConfigDetails, loadValuations]);

  const selectedVal = useMemo(
    () => valRuns.find((v) => v.id === valRunId),
    [valRuns, valRunId]
  );

  async function handleCreateBlankConfig() {
    if (!company || !canEdit) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const row = {
        revenue_growth: { value: draftGrowth, methodology: 'Manual setup input' },
        operating_margin_before_depreciation: {
          value: draftMargin,
          methodology: 'Manual setup input',
        },
        tax_rate: { value: draftTax, methodology: 'Manual setup input' },
        capex_share: { value: draftCapex, methodology: 'Manual setup input' },
        interest_rate: { value: draftInterest, methodology: 'Manual setup input' },
        dividend_payout: { value: draftPayout, methodology: 'Manual setup input' },
      };
      const created = await createForecastConfig({
        company_id: company.id,
        name: newName.trim() || `${company.legal_name} ${fiscalYear(period || '2025-03-31')} Model`,
        scope: basis?.scope ?? 'consolidated',
        standard: basis?.standard ?? null,
        currency,
        opening_end: period || '2025-03-31',
        analysis_run_id: analysisRunId || null,
        use_suggestions: useSuggestions,
        annual_assumptions: Array.from({ length: horizon }, () => row),
        use_illustrative_scenarios: true,
        change_reason: 'Initial configuration from Modeling workspace',
      });
      setNewName('');
      await loadConfigs();
      setConfigId(created.id);
      setNotice(`Created configuration "${created.name}".`);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed creating configuration');
    } finally {
      setBusy(false);
    }
  }

  async function handleSaveVersion() {
    if (!configId || !canEdit || versions.length === 0) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const latest = versions[versions.length - 1];
      const updatedYears = latest.annual_assumptions.map((year) => {
        const clone: Record<string, { value: string; methodology: string }> = {};
        for (const [k, v] of Object.entries(year)) {
          if (v.value != null)
            clone[k] = { value: v.value, methodology: v.methodology };
        }
        clone.revenue_growth = { value: draftGrowth, methodology: 'UI revision' };
        clone.operating_margin_before_depreciation = {
          value: draftMargin,
          methodology: 'UI revision',
        };
        clone.tax_rate = { value: draftTax, methodology: 'UI revision' };
        clone.capex_share = { value: draftCapex, methodology: 'UI revision' };
        clone.interest_rate = { value: draftInterest, methodology: 'UI revision' };
        clone.dividend_payout = { value: draftPayout, methodology: 'UI revision' };
        return clone;
      });
      const overrides: Record<string, { value: string; methodology: string }> = {};
      for (const [k, v] of Object.entries(latest.opening_overrides)) {
        if (v.value != null)
          overrides[k] = { value: v.value, methodology: v.methodology };
      }
      const nextVer = await appendConfigVersion(configId, {
        analysis_run_id: latest.analysis_run_id,
        use_suggestions: latest.use_suggestions,
        monetary_quantum: latest.monetary_quantum,
        opening_overrides: overrides,
        annual_assumptions: updatedYears,
        use_illustrative_scenarios: true,
        minimum_cash: latest.minimum_cash,
        change_reason: changeReason.trim() || 'Assumption revision',
      });
      await loadConfigDetails(configId);
      setNotice(`Saved immutable version v${nextVer.version}.`);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed saving version');
    } finally {
      setBusy(false);
    }
  }

  async function handleSubmitForecastRun() {
    if (!configId || !canEdit) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const cfg = configs.find((c) => c.id === configId);
      const baseScen =
        versions[versions.length - 1]?.scenarios.find((s) => s.kind === 'base')
          ?.name ?? `${cfg?.name ?? 'Model'} Base`;
      const accepted = await submitForecastRun(configId, {
        version: selectedVersionNum ?? undefined,
        sensitivities: [
          {
            scenario_name: baseScen,
            axes: [
              {
                assumption: sensAssumption,
                start: sensStart,
                stop: sensStop,
                step: sensStep,
                year: 1,
              },
            ],
            outcome: sensOutcome,
            year: 1,
          },
        ],
        idempotency_key: `ui-fc-${configId}-${Date.now()}`,
      });
      setActiveJob({
        id: accepted.job_id,
        job_type: accepted.job_type,
        status: accepted.status as JobStatusInfo['status'],
        progress: 0,
        error_message: null,
        result_json: null,
      });
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed submitting forecast job');
    } finally {
      setBusy(false);
    }
  }

  async function handleSubmitValuation() {
    if (!company || !runId || !canEdit) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      let compFields: Record<string, unknown> = {};
      if (compJson.trim()) {
        const parsed = JSON.parse(compJson) as {
          target_comparable?: unknown;
          peer_comparables?: unknown[];
        };
        if (parsed.target_comparable)
          compFields.target_comparable = parsed.target_comparable;
        if (Array.isArray(parsed.peer_comparables))
          compFields.peer_comparables = parsed.peer_comparables;
      }
      const accepted = await submitValuationRun({
        company_id: company.id,
        forecast_run_id: runId,
        scenario_name: scenarioName || undefined,
        valuation_nature: compFields.target_comparable
          ? 'market_calibrated'
          : 'illustrative_scenario_based',
        currency,
        wacc: {
          equity_weight: { value: waccEqWeight, methodology: 'Illustrative UI weight' },
          debt_weight: { value: waccDebtWeight, methodology: 'Illustrative UI weight' },
          cost_of_equity: { value: waccKe, methodology: 'Illustrative UI Ke' },
          cost_of_debt: { value: waccKd, methodology: 'Illustrative UI Kd' },
          tax_rate: { value: waccTax, methodology: 'Illustrative UI tax rate' },
        },
        terminal_method: termMethod,
        terminal:
          termMethod === 'perpetual_growth'
            ? { terminal_growth: { value: termGrowth, methodology: 'Illustrative g' } }
            : { exit_multiple: { value: termMultiple, methodology: 'Illustrative exit multiple' } },
        sensitivity_wacc_axis: { start: '0.09', stop: '0.13', step: '0.01' },
        sensitivity_growth_axis: { start: '0.02', stop: '0.05', step: '0.01' },
        ...compFields,
        idempotency_key: `ui-val-${runId}-${Date.now()}`,
      });
      setActiveJob({
        id: accepted.job_id,
        job_type: accepted.job_type,
        status: accepted.status as JobStatusInfo['status'],
        progress: 0,
        error_message: null,
        result_json: null,
      });
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed submitting valuation job');
    } finally {
      setBusy(false);
    }
  }

  if (!company) return <Empty>Select a company to open Financial Modeling.</Empty>;

  const activeConfig = configs.find((c) => c.id === configId);

  return (
    <div className="modeling-shell">
      <ResearchTitle
        title="Financial modeling"
        meta={`${company.legal_name} · ${human(activeConfig?.scope ?? basis?.scope ?? 'consolidated')} · ${activeConfig?.standard ?? basis?.standard ?? 'Standard unconfirmed'} · ${moneyUnit(currency)}`}
      >
        <Segments
          label="Modeling workspace views"
          value={tab}
          options={SUB_TABS}
          onChange={(v) => setTab(v as SubTab)}
        />
      </ResearchTitle>

      <div className="modeling-toolbar">
        <div className="modeling-selectors">
          <label>
            Configuration
            <select
              aria-label="Forecast configuration"
              value={configId}
              onChange={(e) => setConfigId(e.target.value)}
            >
              {configs.length === 0 && <option value="">None saved</option>}
              {configs.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name} (v{c.current_version})
                </option>
              ))}
            </select>
          </label>
          <label>
            Forecast run
            <select
              aria-label="Forecast run"
              value={runId}
              onChange={(e) => setRunId(e.target.value)}
            >
              {runs.length === 0 && <option value="">No runs yet</option>}
              {runs.map((r) => (
                <option key={r.id} value={r.id}>
                  {dateLabel(r.created_at)} · {r.complete ? 'Complete' : 'Incomplete'}
                </option>
              ))}
            </select>
          </label>
          {selectedRun && (
            <label>
              Scenario
              <select
                aria-label="Active scenario"
                value={scenarioName}
                onChange={(e) => setScenarioName(e.target.value)}
              >
                {selectedRun.scenarios.map((s) => (
                  <option key={s.id} value={s.scenario_name}>
                    {s.scenario_name} ({human(s.scenario_kind)})
                  </option>
                ))}
              </select>
            </label>
          )}
        </div>
        {!canEdit && (
          <span className="readonly-note">Viewer mode · read-only access</span>
        )}
      </div>

      {error && (
        <div className="error-banner" role="alert">
          {error}
        </div>
      )}
      {notice && (
        <div className="job-banner" role="status">
          <span>{notice}</span>
        </div>
      )}
      {activeJob && (
        <div
          className={`job-banner ${activeJob.status === 'failed' ? 'failed' : ''}`}
          role="status"
        >
          <span>
            Worker job <strong>{human(activeJob.job_type)}</strong> ·{' '}
            <Status status={activeJob.status} /> ({activeJob.progress}%)
            {activeJob.error_message ? ` — ${activeJob.error_message}` : ''}
          </span>
          {canEdit && (
            <div className="modeling-actions" style={{ marginTop: 0 }}>
              {['pending', 'running'].includes(activeJob.status) && (
                <button
                  type="button"
                  className="secondary-button"
                  onClick={async () => setActiveJob(await cancelJob(activeJob.id))}
                >
                  Cancel job
                </button>
              )}
              {activeJob.status === 'failed' && (
                <button
                  type="button"
                  className="secondary-button"
                  onClick={async () => setActiveJob(await retryJob(activeJob.id))}
                >
                  Retry job
                </button>
              )}
            </div>
          )}
        </div>
      )}

      {tab === 'setup' && (
        <div className="modeling-grid">
          <section className="modeling-panel">
            <h3>Assumptions & version control</h3>
            <p className="modeling-meta">
              Historical inputs stay immutable. Manual changes append a new
              version with full provenance.
            </p>
            <div className="modeling-form">
              <label>
                Config name (new)
                <input
                  value={newName}
                  onChange={(e) => setNewName(e.target.value)}
                  disabled={!canEdit}
                  placeholder="FY2025 Base Model"
                />
              </label>
              <label>
                Horizon (years)
                <select
                  value={horizon}
                  onChange={(e) => setHorizon(Number(e.target.value))}
                  disabled={!canEdit}
                >
                  <option value={3}>3 years</option>
                  <option value={4}>4 years</option>
                  <option value={5}>5 years</option>
                </select>
              </label>
              <label>
                Revenue growth (fraction)
                <input
                  value={
                    growthFocused
                      ? draftGrowth
                      : displayAssumptionValue(draftGrowth)
                  }
                  title={`Exact stored value: ${draftGrowth}`}
                  onFocus={() => setGrowthFocused(true)}
                  onBlur={() => setGrowthFocused(false)}
                  onChange={(e) => setDraftGrowth(e.target.value)}
                  disabled={!canEdit}
                />
              </label>
              <label>
                Pre-dep op. margin
                <input
                  value={draftMargin}
                  onChange={(e) => setDraftMargin(e.target.value)}
                  disabled={!canEdit}
                />
              </label>
              <label>
                Tax rate
                <input
                  value={draftTax}
                  onChange={(e) => setDraftTax(e.target.value)}
                  disabled={!canEdit}
                />
              </label>
              <label>
                Capex / revenue
                <input
                  value={draftCapex}
                  onChange={(e) => setDraftCapex(e.target.value)}
                  disabled={!canEdit}
                />
              </label>
              <label>
                Interest rate
                <input
                  value={draftInterest}
                  onChange={(e) => setDraftInterest(e.target.value)}
                  disabled={!canEdit}
                />
              </label>
              <label>
                Dividend payout
                <input
                  value={draftPayout}
                  onChange={(e) => setDraftPayout(e.target.value)}
                  disabled={!canEdit}
                />
              </label>
              <label style={{ gridColumn: '1 / -1' }}>
                Version change reason
                <input
                  value={changeReason}
                  onChange={(e) => setChangeReason(e.target.value)}
                  disabled={!canEdit}
                />
              </label>
              <label style={{ flexDirection: 'row', alignItems: 'center', gap: 6, gridColumn: '1 / -1' }}>
                <input
                  type="checkbox"
                  checked={useSuggestions}
                  onChange={(e) => setUseSuggestions(e.target.checked)}
                  disabled={!canEdit}
                />
                Apply eligible historical suggestions where manual overrides are omitted
              </label>
            </div>
            <details style={{ marginBottom: 10, fontSize: 11.5 }}>
              <summary style={{ cursor: 'pointer', color: 'var(--muted)' }}>
                Sensitivity sweep parameters
              </summary>
              <div className="modeling-form" style={{ marginTop: 8 }}>
                <label>
                  Assumption
                  <select
                    value={sensAssumption}
                    onChange={(e) => setSensAssumption(e.target.value)}
                    disabled={!canEdit}
                  >
                    <option value="operating_margin_before_depreciation">Operating margin</option>
                    <option value="revenue_growth">Revenue growth</option>
                    <option value="interest_rate">Interest rate</option>
                    <option value="capex_share">Capex share</option>
                    <option value="receivable_days">Receivable days (DSO)</option>
                    <option value="inventory_days">Inventory days (DIO)</option>
                    <option value="payable_days">Payable days (DPO)</option>
                  </select>
                </label>
                <label>
                  Outcome
                  <select
                    value={sensOutcome}
                    onChange={(e) => setSensOutcome(e.target.value)}
                    disabled={!canEdit}
                  >
                    <option value="closing_cash">Closing cash</option>
                    <option value="revenue">Revenue</option>
                    <option value="net_income">Net income</option>
                    <option value="operating_profit">EBIT</option>
                  </select>
                </label>
                <label>Start<input value={sensStart} onChange={(e) => setSensStart(e.target.value)} disabled={!canEdit} /></label>
                <label>Stop<input value={sensStop} onChange={(e) => setSensStop(e.target.value)} disabled={!canEdit} /></label>
                <label>Step<input value={sensStep} onChange={(e) => setSensStep(e.target.value)} disabled={!canEdit} /></label>
              </div>
            </details>
            <div className="modeling-actions">
              <button
                type="button"
                className="secondary-button"
                disabled={!canEdit || busy}
                onClick={handleCreateBlankConfig}
              >
                Create config
              </button>
              <button
                type="button"
                className="secondary-button"
                disabled={!canEdit || busy || !configId}
                onClick={handleSaveVersion}
              >
                Save new version
              </button>
              <button
                type="button"
                className="primary-button"
                disabled={!canEdit || busy || !configId}
                onClick={handleSubmitForecastRun}
              >
                Run forecast & sensitivity
              </button>
            </div>

            {versions.length > 0 && (
              <>
                <h3 style={{ marginTop: 16 }}>Version history</h3>
                <div className="version-list">
                  {versions.map((v) => {
                    const activeVer = selectedVersionNum ?? activeConfig?.current_version;
                    return (
                      <button
                        type="button"
                        key={v.id}
                        className={`version-item ${v.version === activeVer ? 'active' : ''}`}
                        onClick={async () => {
                          setSelectedVersionNum(v.version);
                          try {
                            setReadiness(await getConfigReadiness(configId, v.version));
                          } catch (e) {
                            setError(e instanceof Error ? e.message : 'Unable to inspect version');
                          }
                        }}
                      >
                        <span>
                          <strong>v{v.version}</strong> · {v.change_reason}
                        </span>
                        <span className="muted">
                          {dateLabel(v.created_at)} · {v.config_sha256.slice(0, 8)}
                        </span>
                      </button>
                    );
                  })}
                </div>
              </>
            )}
          </section>

          <section className="modeling-panel">
            <h3>Readiness & missing inputs</h3>
            {!readiness ? (
              <Empty>Select or create a configuration to inspect readiness.</Empty>
            ) : (
              <>
                <div className="kpi-strip">
                  <div className="kpi-cell">
                    <small>Forecast status</small>
                    <strong>{readiness.complete ? 'Complete' : 'Incomplete'}</strong>
                  </div>
                  <div className="kpi-cell">
                    <small>Observed opening</small>
                    <strong>{readiness.historical_opening_keys.length} / 11</strong>
                  </div>
                  <div className="kpi-cell">
                    <small>Historical suggestions</small>
                    <strong>{readiness.historical_suggestion_keys.length}</strong>
                  </div>
                  <div className="kpi-cell">
                    <small>Missing inputs</small>
                    <strong>{readiness.requirements.length}</strong>
                  </div>
                </div>
                {readiness.requirements.length === 0 ? (
                  <p className="flag-tag ok">
                    All required opening balances and annual assumptions supplied.
                  </p>
                ) : (
                  <div className="table-wrap">
                    <table className="financial-table">
                      <thead>
                        <tr>
                          <th>Input</th>
                          <th>Kind</th>
                          <th>Period</th>
                          <th>Reason</th>
                        </tr>
                      </thead>
                      <tbody>
                        {readiness.requirements.slice(0, 14).map((req) => (
                          <tr key={`${req.kind}-${req.name}-${req.end}`}>
                            <td>{human(req.name)}</td>
                            <td>
                              <span className="prov-pill">{human(req.kind)}</span>
                            </td>
                            <td className="numeric">{fiscalYear(req.end)}</td>
                            <td className="muted">{req.reason}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </>
            )}
          </section>
        </div>
      )}

      {tab === 'projections' && (
        <section className="modeling-panel">
          <h3>
            Projected statements & schedules ({scenarioName || 'No scenario'})
          </h3>
          {!model ? (
            <Empty>Run a forecast to inspect projected statements.</Empty>
          ) : (
            <>
              <p className="modeling-meta">
                Opening period {dateLabel(model.opening_end)} · Display unit:{' '}
                {moneyUnit(currency)}. Click any opening input badge to view
                provenance.
              </p>
              <div className="table-wrap">
                <table className="financial-table">
                  <thead>
                    <tr>
                      <th>Line item</th>
                      <th className="numeric">
                        {fiscalYear(model.opening_end)} (Hist)
                      </th>
                      {model.years.map((y) => (
                        <th key={y.end} className="numeric current-column">
                          {fiscalYear(y.end)} (Proj)
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    <tr className="section-row">
                      <th colSpan={model.years.length + 2}>Income statement</th>
                    </tr>
                    {IS_ROWS.map(([code, label]) => (
                      <tr key={`is-${code}`}>
                        <th scope="row">{label}</th>
                        <td className="numeric muted">
                          {code === 'revenue' && model.opening.revenue ? (
                            <button
                              type="button"
                              className="table-value"
                              onClick={() => setEvidenceNote(model.opening.revenue)}
                            >
                              {fmtMoney(model.opening.revenue.value, currency)}
                            </button>
                          ) : (
                            '—'
                          )}
                        </td>
                        {model.years.map((y) => (
                          <td key={y.end} className="numeric">
                            {fmtMoney(y.income_statement[code], currency)}
                          </td>
                        ))}
                      </tr>
                    ))}
                    <tr className="section-row">
                      <th colSpan={model.years.length + 2}>Balance sheet</th>
                    </tr>
                    {BS_ROWS.map(([code, label]) => (
                      <tr key={`bs-${code}`}>
                        <th scope="row">{label}</th>
                        <td className="numeric muted">
                          {model.opening[code] ? (
                            <button
                              type="button"
                              className="table-value"
                              onClick={() => setEvidenceNote(model.opening[code])}
                            >
                              {fmtMoney(model.opening[code].value, currency)}
                            </button>
                          ) : (
                            '—'
                          )}
                        </td>
                        {model.years.map((y) => (
                          <td key={y.end} className="numeric">
                            {fmtMoney(y.balance_sheet[code], currency)}
                          </td>
                        ))}
                      </tr>
                    ))}
                    <tr className="section-row">
                      <th colSpan={model.years.length + 2}>Cash flow</th>
                    </tr>
                    {CF_ROWS.map(([code, label]) => (
                      <tr key={`cf-${code}`}>
                        <th scope="row">{label}</th>
                        <td className="numeric muted">—</td>
                        {model.years.map((y) => (
                          <td key={y.end} className="numeric">
                            {fmtMoney(y.cash_flow[code], currency)}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <h3 style={{ marginTop: 18 }}>Accounting reconciliation checks</h3>
              <div className="table-wrap">
                <table className="financial-table">
                  <thead>
                    <tr>
                      <th>Check</th>
                      {reconChecks.map((r) => (
                        <th key={r.end} className="numeric">
                          {fiscalYear(r.end)}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {[
                      'opening_balance_sheet',
                      'closing_balance_sheet',
                      'cash_rollforward',
                      'cash_matches_balance_sheet',
                      'retained_earnings',
                      'fixed_assets',
                      'debt',
                    ].map((chk) => (
                      <tr key={chk}>
                        <td>{human(chk)}</td>
                        {reconChecks.map((r) => {
                          const v = r.checks[chk];
                          const ok = v !== null && Number(v) === 0;
                          return (
                            <td key={r.end} className="numeric">
                              <span
                                className={`flag-tag ${v === null ? '' : ok ? 'ok' : 'err'}`}
                              >
                                {v === null ? 'Unavailable' : fmtMoney(v, currency, 2)}
                              </span>
                            </td>
                          );
                        })}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {evidenceNote && (
                <div className="disclosure-strip" style={{ marginTop: 12 }}>
                  <strong>
                    Input provenance · {provenanceTag(evidenceNote.source, evidenceNote.status)}
                  </strong>
                  <span>{evidenceNote.methodology}</span>
                  <button
                    type="button"
                    className="secondary-button"
                    style={{ justifySelf: 'start' }}
                    onClick={() => setEvidenceNote(null)}
                  >
                    Dismiss
                  </button>
                </div>
              )}
            </>
          )}
        </section>
      )}

      {tab === 'scenarios' && (
        <div className="modeling-grid">
          <section className="modeling-panel">
            <h3>Scenario comparison (final projected year)</h3>
            {!selectedRun ? (
              <Empty>Run a forecast to compare scenarios.</Empty>
            ) : (
              <>
                <ScenarioBarChart
                  scenarios={selectedRun.scenarios}
                  currency={currency}
                />
                <div className="table-wrap" style={{ marginTop: 12 }}>
                  <table className="financial-table">
                    <thead>
                      <tr>
                        <th>Scenario</th>
                        <th className="numeric">Revenue</th>
                        <th className="numeric">Net income</th>
                        <th className="numeric">Closing cash</th>
                        <th className="numeric">Peak funding</th>
                        <th>Status</th>
                      </tr>
                    </thead>
                    <tbody>
                      {selectedRun.scenarios.map((s) => {
                        const last = s.comparison[s.comparison.length - 1]?.values;
                        return (
                          <tr key={s.id}>
                            <th scope="row">{s.scenario_name}</th>
                            <td className="numeric">
                              {fmtMoney(last?.revenue, currency)}
                            </td>
                            <td className="numeric">
                              {fmtMoney(last?.net_income, currency)}
                            </td>
                            <td className="numeric">
                              {fmtMoney(last?.closing_cash, currency)}
                            </td>
                            <td className="numeric">
                              {fmtMoney(s.peak_funding_requirement, currency)}
                            </td>
                            <td>
                              <Status
                                status={s.complete ? 'complete' : 'incomplete'}
                              />
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </>
            )}
          </section>

          <section className="modeling-panel">
            <h3>Forecast sensitivity</h3>
            {!fcSens ? (
              <Empty>No sensitivity sweep attached to this scenario.</Empty>
            ) : (
              <>
                <p className="modeling-meta">
                  Outcome: {human(fcSens.outcome)} · Base:{' '}
                  {fmtMoney(fcSens.base_value, currency)}
                </p>
                <table className="heatmap-table">
                  <thead>
                    <tr>
                      <th>{human(fcSens.axes[0].assumption)}</th>
                      <th>Outcome</th>
                      <th>Delta vs base</th>
                      <th>% change</th>
                      <th>Status</th>
                    </tr>
                  </thead>
                  <tbody>
                    {fcSens.cells.map((c) => (
                      <tr key={c.coordinates.join(',')}>
                        <td>{c.coordinates.join(' × ')}</td>
                        <td>{fmtMoney(c.value, currency)}</td>
                        <td>{fmtMoney(c.absolute_change, currency)}</td>
                        <td>
                          {c.percentage_change != null
                            ? `${formatDecimal(c.percentage_change, 0, 1)}%`
                            : c.percentage_unavailable_reason ?? '—'}
                        </td>
                        <td>{human(c.status)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </>
            )}
          </section>
        </div>
      )}

      {tab === 'financing' && (
        <section className="modeling-panel">
          <h3>Financing requirements & CFADS proxy</h3>
          {!funding ? (
            <Empty>Run a forecast to inspect funding gaps.</Empty>
          ) : (
            <>
              <div className="kpi-strip">
                <div className="kpi-cell">
                  <small>Peak requirement</small>
                  <strong>{fmtMoney(funding.peak_requirement, currency)}</strong>
                </div>
                <div className="kpi-cell">
                  <small>First shortfall</small>
                  <strong>
                    {funding.first_shortfall
                      ? dateLabel(funding.first_shortfall)
                      : funding.shortfall_timing === 'none'
                        ? 'None projected'
                        : 'Unknown'}
                  </strong>
                </div>
                <div className="kpi-cell">
                  <small>Borrowing treatment</small>
                  <strong style={{ fontSize: 13 }}>
                    {human(funding.borrowing_treatment)}
                  </strong>
                </div>
              </div>
              <div className="table-wrap">
                <table className="financial-table">
                  <thead>
                    <tr>
                      <th>Period</th>
                      <th className="numeric">Min cash</th>
                      <th className="numeric">Closing cash (pre-funding)</th>
                      <th className="numeric">Annual gap</th>
                      <th className="numeric">Incremental</th>
                      <th className="numeric">Cumulative peak</th>
                      <th className="numeric">CFADS proxy</th>
                    </tr>
                  </thead>
                  <tbody>
                    {funding.years.map((y) => (
                      <tr key={y.end}>
                        <td>{fiscalYear(y.end)}</td>
                        <td className="numeric">
                          {fmtMoney(y.minimum_cash, currency)}
                        </td>
                        <td className="numeric">
                          {fmtMoney(
                            y.closing_cash_before_additional_funding,
                            currency
                          )}
                        </td>
                        <td className="numeric">
                          {fmtMoney(y.annual_gap, currency)}
                        </td>
                        <td className="numeric">
                          {fmtMoney(y.incremental_funding, currency)}
                        </td>
                        <td className="numeric">
                          {fmtMoney(y.cumulative_funding, currency)}
                        </td>
                        <td className="numeric">
                          {fmtMoney(y.cfads_proxy, currency)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="disclosure-strip" style={{ marginTop: 12 }}>
                <span>
                  High-water funding assumes prior raises sit unremunerated in
                  cash and excludes incremental financing/issuance costs.
                </span>
                <span>
                  Zero projected funding gap does NOT constitute a validated
                  lending decision or credit approval. CFADS is a proxy and
                  retains the interest tax shield when tax &gt; 0.
                </span>
              </div>
            </>
          )}
        </section>
      )}

      {tab === 'valuation' && (
        <div className="modeling-grid">
          <section className="modeling-panel">
            <h3>DCF valuation (illustrative, non-market-calibrated)</h3>
            <div className="modeling-form">
              <label>
                Equity weight
                <input
                  value={waccEqWeight}
                  onChange={(e) => setWaccEqWeight(e.target.value)}
                  disabled={!canEdit}
                />
              </label>
              <label>
                Debt weight
                <input
                  value={waccDebtWeight}
                  onChange={(e) => setWaccDebtWeight(e.target.value)}
                  disabled={!canEdit}
                />
              </label>
              <label>
                Cost of equity
                <input
                  value={waccKe}
                  onChange={(e) => setWaccKe(e.target.value)}
                  disabled={!canEdit}
                />
              </label>
              <label>
                Cost of debt
                <input
                  value={waccKd}
                  onChange={(e) => setWaccKd(e.target.value)}
                  disabled={!canEdit}
                />
              </label>
              <label>
                Tax rate
                <input
                  value={waccTax}
                  onChange={(e) => setWaccTax(e.target.value)}
                  disabled={!canEdit}
                />
              </label>
              <label>
                Terminal method
                <select
                  value={termMethod}
                  onChange={(e) =>
                    setTermMethod(
                      e.target.value as 'perpetual_growth' | 'exit_multiple'
                    )
                  }
                  disabled={!canEdit}
                >
                  <option value="perpetual_growth">Perpetual growth</option>
                  <option value="exit_multiple">Exit multiple (EBITDA proxy)</option>
                </select>
              </label>
              {termMethod === 'perpetual_growth' ? (
                <label>
                  Terminal growth
                  <input
                    value={termGrowth}
                    onChange={(e) => setTermGrowth(e.target.value)}
                    disabled={!canEdit}
                  />
                </label>
              ) : (
                <label>
                  Exit multiple (×)
                  <input
                    value={termMultiple}
                    onChange={(e) => setTermMultiple(e.target.value)}
                    disabled={!canEdit}
                  />
                </label>
              )}
            </div>
            <details style={{ marginBottom: 10, fontSize: 11.5 }}>
              <summary style={{ cursor: 'pointer', color: 'var(--muted)' }}>
                Optional sourced market snapshots for comparable valuation (JSON)
              </summary>
              <textarea
                rows={4}
                style={{ width: '100%', marginTop: 6, fontFamily: 'monospace', fontSize: 11, padding: 6, border: '1px solid var(--border)', borderRadius: 4 }}
                placeholder='{"target_comparable": {...}, "peer_comparables": [...]}'
                value={compJson}
                onChange={(e) => setCompJson(e.target.value)}
                disabled={!canEdit}
              />
            </details>
            <div className="modeling-actions">
              <button
                type="button"
                className="primary-button"
                disabled={!canEdit || busy || !runId}
                onClick={handleSubmitValuation}
              >
                Run illustrative DCF
              </button>
              {valRuns.length > 0 && (
                <select
                  aria-label="Saved valuation run"
                  value={valRunId}
                  onChange={(e) => setValRunId(e.target.value)}
                >
                  {valRuns.map((v) => (
                    <option key={v.id} value={v.id}>
                      {dateLabel(v.created_at)} · {human(v.valuation_nature)}
                    </option>
                  ))}
                </select>
              )}
            </div>

            {selectedVal?.dcf ? (
              <>
                <div className="kpi-strip" style={{ marginTop: 14 }}>
                  <div className="kpi-cell">
                    <small>WACC</small>
                    <strong>{fmtPct(selectedVal.wacc)}</strong>
                  </div>
                  <div className="kpi-cell">
                    <small>Enterprise value</small>
                    <strong>
                      {fmtMoney(selectedVal.enterprise_value, currency)}
                    </strong>
                  </div>
                  <div className="kpi-cell">
                    <small>Equity value</small>
                    <strong>
                      {selectedVal.equity_value
                        ? fmtMoney(selectedVal.equity_value, currency)
                        : 'Unavailable'}
                    </strong>
                  </div>
                  <div className="kpi-cell">
                    <small>Per share</small>
                    <strong>
                      {selectedVal.implied_value_per_share ?? 'Unavailable'}
                    </strong>
                  </div>
                </div>
                <EvBar
                  pvProj={selectedVal.dcf.pv_projected_fcff}
                  pvTv={selectedVal.dcf.terminal.present_value}
                  tvShare={selectedVal.dcf.terminal_value_share_of_ev}
                  currency={currency}
                />
                <div className="flag-list">
                  <span className="flag-tag">
                    {human(selectedVal.valuation_nature)}
                  </span>
                  {selectedVal.dcf.flags.map((f) => (
                    <span key={f} className="flag-tag">
                      {human(f)}
                    </span>
                  ))}
                </div>
                <h3 style={{ marginTop: 14 }}>Enterprise-to-equity bridge</h3>
                <p className="modeling-meta">
                  Missing components are never defaulted to zero.
                </p>
                {selectedVal.dcf.equity_bridge.missing_inputs.length > 0 && (
                  <p className="flag-tag err">
                    Missing bridge inputs:{' '}
                    {selectedVal.dcf.equity_bridge.missing_inputs
                      .map(human)
                      .join(', ')}
                  </p>
                )}
              </>
            ) : (
              <div style={{ marginTop: 12 }}>
                <Empty>No valuation run executed yet for this forecast.</Empty>
              </div>
            )}
          </section>

          <section className="modeling-panel">
            <h3>WACC × terminal-growth sensitivity</h3>
            {selectedVal?.sensitivity ? (
              <ValuationHeatmap
                sensitivity={selectedVal.sensitivity}
                currency={currency}
              />
            ) : (
              <Empty>Run a DCF valuation to populate the sensitivity matrix.</Empty>
            )}

            <h3 style={{ marginTop: 16 }}>Valuation readiness</h3>
            {(selectedVal?.readiness ?? valReady) ? (
              <table className="financial-table">
                <thead>
                  <tr>
                    <th>Methodology</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody>
                  {Object.entries(
                    (selectedVal?.readiness ?? valReady)!.methodologies
                  ).map(([k, st]) => (
                    <tr key={k}>
                      <td>{human(k)}</td>
                      <td>
                        <Status status={st} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <Empty>Select a forecast run to check valuation readiness.</Empty>
            )}

            <h3 style={{ marginTop: 16 }}>Comparable multiples</h3>
            {selectedVal?.comparables && selectedVal.comparables.length > 0 ? (
              <table className="financial-table">
                <thead>
                  <tr>
                    <th>Multiple</th>
                    <th className="numeric">Peers</th>
                    <th className="numeric">Median</th>
                  </tr>
                </thead>
                <tbody>
                  {selectedVal.comparables.map((c) => (
                    <tr key={c.multiple}>
                      <td>{human(c.multiple)}</td>
                      <td className="numeric">{c.eligible_count}</td>
                      <td className="numeric">
                        {formatDecimal(c.median_multiple, 0, 2)}×
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <p className="modeling-meta">
                No sourced market snapshots provided; comparable valuation
                remains blocked.
              </p>
            )}
          </section>
        </div>
      )}

      {disclosures.length > 0 && (
        <div className="disclosure-strip">
          {disclosures.map((d) => (
            <span key={d}>• {d}</span>
          ))}
        </div>
      )}
    </div>
  );
}

function ScenarioBarChart({
  scenarios,
  currency,
}: {
  scenarios: ForecastRunSummary['scenarios'];
  currency: string;
}) {
  const series = scenarios.map((s) => {
    const v = s.comparison[s.comparison.length - 1]?.values;
    return {
      name: human(s.scenario_kind),
      rev: v?.revenue ? Number(v.revenue) : 0,
      ni: v?.net_income ? Number(v.net_income) : 0,
      cash: v?.closing_cash ? Number(v.closing_cash) : 0,
    };
  });
  const maxVal = Math.max(
    1,
    ...series.flatMap((d) => [Math.abs(d.rev), Math.abs(d.ni), Math.abs(d.cash)])
  );
  return (
    <div>
      <svg
        className="scenario-chart"
        viewBox="0 0 600 170"
        role="img"
        aria-label={`Final year scenario comparison in ${moneyUnit(currency)}`}
      >
        <line x1="20" y1="140" x2="580" y2="140" stroke="#dddfd6" />
        {series.map((d, idx) => {
          const baseX = 70 + idx * 170;
          const h = (val: number) => Math.max(2, (Math.max(0, val) / maxVal) * 115);
          return (
            <g key={d.name}>
              <rect
                x={baseX}
                y={140 - h(d.rev)}
                width="34"
                height={h(d.rev)}
                fill="#285e48"
              />
              <rect
                x={baseX + 40}
                y={140 - h(d.ni)}
                width="34"
                height={h(d.ni)}
                fill="#5d8471"
              />
              <rect
                x={baseX + 80}
                y={140 - h(d.cash)}
                width="34"
                height={h(d.cash)}
                fill="#a8b5ab"
              />
              <text
                x={baseX + 57}
                y="158"
                textAnchor="middle"
                fontSize="11"
                fill="#505f57"
              >
                {d.name}
              </text>
            </g>
          );
        })}
      </svg>
      <div className="ev-legend">
        <span>■ Revenue</span>
        <span style={{ color: '#5d8471' }}>■ Net income</span>
        <span style={{ color: '#65736a' }}>■ Closing cash</span>
        <span>Zero-based scale ({moneyUnit(currency)})</span>
      </div>
    </div>
  );
}

function EvBar({
  pvProj,
  pvTv,
  tvShare,
  currency,
}: {
  pvProj: Decimal;
  pvTv: Decimal;
  tvShare: Decimal;
  currency: string;
}) {
  const share = tvShare != null ? Math.min(100, Math.max(0, Number(tvShare) * 100)) : 0;
  const warn = share > 80;
  return (
    <div className="ev-breakdown">
      <div className="ev-bar-track">
        <div className="ev-bar-proj" style={{ width: `${100 - share}%` }} />
        <div
          className={`ev-bar-tv ${warn ? 'warn' : ''}`}
          style={{ width: `${share}%` }}
        />
      </div>
      <div className="ev-legend">
        <span>PV forecast FCFF: {fmtMoney(pvProj, currency)}</span>
        <span>
          PV terminal value: {fmtMoney(pvTv, currency)} ({share.toFixed(1)}%)
        </span>
      </div>
    </div>
  );
}

function ValuationHeatmap({
  sensitivity,
  currency,
}: {
  sensitivity: NonNullable<ValuationRun['sensitivity']>;
  currency: string;
}) {
  const lookup = new Map(
    sensitivity.cells.map((c) => [`${c.wacc}|${c.terminal_growth}`, c])
  );
  const nums = sensitivity.cells
    .filter((c) => c.status === 'available' && c.enterprise_value != null)
    .map((c) => Number(c.enterprise_value));
  const min = nums.length ? Math.min(...nums) : 0;
  const max = nums.length ? Math.max(...nums) : 0;

  return (
    <div className="table-wrap">
      <table className="heatmap-table">
        <thead>
          <tr>
            <th>WACC \ g</th>
            {sensitivity.terminal_growth_values.map((g) => (
              <th key={g}>{fmtPct(g)}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {sensitivity.wacc_values.map((w) => (
            <tr key={w}>
              <th>{fmtPct(w)}</th>
              {sensitivity.terminal_growth_values.map((g) => {
                const cell = lookup.get(`${w}|${g}`);
                const val =
                  cell?.status === 'available' && cell.enterprise_value != null
                    ? Number(cell.enterprise_value)
                    : null;
                return (
                  <td
                    key={g}
                    className={modelingHeatTone(val, min, max)}
                    title={cell?.reason ?? cell?.flags.join(', ')}
                  >
                    {cell?.status === 'available'
                      ? fmtMoney(cell.enterprise_value, currency, 0)
                      : cell?.status === 'invalid'
                        ? 'N/A'
                        : '—'}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
