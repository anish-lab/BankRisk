import { useCallback, useEffect, useState } from 'react';
import type { Basis, Company, User } from './api';
import {
  appendCreditConfigVersion,
  cancelCreditJob,
  createCreditConfig,
  decimalToPercent,
  displayUnitInfo,
  formatBpsDiff,
  formatMoneyExactTooltip,
  formatMoneyScaled,
  formatPercentValue,
  getCreditConfig,
  getCreditJob,
  getCreditReadiness,
  getCreditRun,
  inputUnitLabel,
  listCreditConfigs,
  listCreditRuns,
  listForecastRunsForCompany,
  percentToDecimal,
  provenanceBadgeLabel,
  retryCreditJob,
  submitCreditRun,
} from './credit-api';
import type {
  AmountUnit,
  CreditConfig,
  CreditJob,
  CreditReadiness,
  CreditRunDetail,
  CreditRunSummary,
  InputProvenance,
} from './credit-api';
import { CreditMemorandum } from './credit-memo';
import { Empty } from './components';
import { dateLabel, formatDecimal, human } from './format';

type Tab =
  | 'overview'
  | 'borrower'
  | 'loan'
  | 'affordability'
  | 'risk'
  | 'pricing'
  | 'memo';

type DebtScheduleRow = {
  end: string;
  principal: string;
  interest: string;
  leases: string;
  provenance: InputProvenance;
};

const TABS: ReadonlyArray<[Tab, string]> = [
  ['overview', 'Overview'],
  ['borrower', 'Borrower assessment'],
  ['loan', 'Loan setup & schedule'],
  ['affordability', 'Affordability'],
  ['risk', 'Credit risk'],
  ['pricing', 'Profitability & pricing'],
  ['memo', 'Credit memo'],
];

function ProvBadge({ provenance }: { provenance?: string | null }) {
  const cls =
    provenance === 'sourced_contractual'
      ? 'contractual'
      : provenance === 'hypothetical_assumption'
        ? 'hypothetical'
        : 'unavailable';
  return <span className={`prov-badge ${cls}`}>{provenanceBadgeLabel(provenance)}</span>;
}

export function CorporateBankingView({
  company,
  companies,
  onSelectCompany,
  user,
  basis,
  period,
  analysisRunId,
}: {
  company: Company | null;
  companies: Company[];
  onSelectCompany: (id: string) => void;
  user: User;
  basis: Basis | null;
  period: string;
  analysisRunId: string;
}) {
  const canEdit = user.role === 'analyst' || user.role === 'admin';
  const [tab, setTab] = useState<Tab>('overview');
  const [configs, setConfigs] = useState<CreditConfig[]>([]);
  const [configId, setConfigId] = useState('');
  const [configDetail, setConfigDetail] = useState<CreditConfig | null>(null);
  const [selectedVersion, setSelectedVersion] = useState<number | null>(null);
  const [readiness, setReadiness] = useState<CreditReadiness | null>(null);
  const [runs, setRuns] = useState<CreditRunSummary[]>([]);
  const [runId, setRunId] = useState('');
  const [runDetail, setRunDetail] = useState<CreditRunDetail | null>(null);
  const [forecastRuns, setForecastRuns] = useState<Array<{ id: string; label: string }>>([]);
  const [activeJob, setActiveJob] = useState<CreditJob | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  // Authoritative unit metadata + editable configuration form state
  const [amountUnit, setAmountUnit] = useState<AmountUnit>('millions');
  const [cfgName, setCfgName] = useState('FY2025 Credit Review');
  const [forecastRunId, setForecastRunId] = useState('');
  const [loanPrincipal, setLoanPrincipal] = useState('100000');
  const [loanRatePct, setLoanRatePct] = useState('8.28');
  const [loanTenureMonths, setLoanTenureMonths] = useState('60');
  const [loanFrequency, setLoanFrequency] = useState('annual');
  const [loanStructure, setLoanStructure] = useState('equal_principal');
  const [loanOrigination, setLoanOrigination] = useState(period || '2025-03-31');
  const [loanGrace, setLoanGrace] = useState('0');
  const [loanUpfrontFee, setLoanUpfrontFee] = useState('500');
  const [loanProvenance, setLoanProvenance] = useState<InputProvenance>('hypothetical_assumption');
  const [covDscr, setCovDscr] = useState('1.25');
  const [covIc, setCovIc] = useState('2.50');
  const [covDebtEbitda, setCovDebtEbitda] = useState('3.50');
  const [covMinCash, setCovMinCash] = useState('0');
  const [leaseProvisional, setLeaseProvisional] = useState(true);
  const [leasesInPrinInt, setLeasesInPrinInt] = useState(false);
  const [debtRows, setDebtRows] = useState<DebtScheduleRow[]>([]);
  const [debtRowsJson, setDebtRowsJson] = useState('');
  // Credit risk inputs (exclusive manual LGD vs collateral)
  const [pdBasis, setPdBasis] = useState('conditional_hazard');
  const [pdPct, setPdPct] = useState('1.00');
  const [lgdMode, setLgdMode] = useState<'manual' | 'collateral' | 'none'>('manual');
  const [lgdPct, setLgdPct] = useState('45');
  const [collMarketValue, setCollMarketValue] = useState('');
  const [collHaircutPct, setCollHaircutPct] = useState('30');
  const [collCosts, setCollCosts] = useState('0');
  const [riskProvenance, setRiskProvenance] = useState<InputProvenance>('hypothetical_assumption');
  // Economics & pricing inputs
  const [cofPct, setCofPct] = useState('6.50');
  const [opexAnnual, setOpexAnnual] = useState('150');
  const [taxPct, setTaxPct] = useState('25');
  const [capRatioPct, setCapRatioPct] = useState('8');
  const [cocPct, setCocPct] = useState('12');
  const [targetRarocPct, setTargetRarocPct] = useState('15');
  const [discPct, setDiscPct] = useState('8.28');
  const [changeReason, setChangeReason] = useState('Analyst configuration update');

  const ccy =
    runDetail?.currency ??
    configDetail?.currency ??
    basis?.currency ??
    company?.reporting_currency ??
    'INR';
  const resultUnit: AmountUnit =
    runDetail?.evidence.amount_unit ??
    configDetail?.versions.find((v) => v.version === (selectedVersion ?? configDetail.current_version))
      ?.amount_unit ??
    amountUnit;
  const editUnitInfo = displayUnitInfo(ccy, amountUnit);
  const resUnitInfo = displayUnitInfo(ccy, resultUnit);
  const editUnitText = inputUnitLabel(ccy, amountUnit);

  const money = (val: string | null | undefined, digits = 2) =>
    formatMoneyScaled(val, ccy, resultUnit, digits);
  const tip = (val: string | null | undefined) =>
    formatMoneyExactTooltip(val, ccy, resultUnit);
  const editHint = (raw: string) =>
    raw.trim() ? `= ${formatMoneyScaled(raw, ccy, amountUnit, 2)}` : 'Empty = unavailable';

  const hydrateFromVersion = useCallback((cfg: CreditConfig, verNum: number) => {
    const ver =
      cfg.versions.find((v) => v.version === verNum) ??
      cfg.versions[cfg.versions.length - 1];
    if (!ver) return;
    setAmountUnit(ver.amount_unit ?? 'units');
    setForecastRunId(ver.forecast_run_id ?? '');
    const pl = ver.proposed_loan as Record<string, string | number> | null;
    if (pl) {
      setLoanPrincipal(String(pl.principal ?? ''));
      setLoanRatePct(decimalToPercent(String(pl.annual_interest_rate ?? '')));
      setLoanTenureMonths(String(pl.tenure_months ?? '60'));
      setLoanFrequency(String(pl.frequency ?? 'annual'));
      setLoanStructure(String(pl.structure ?? 'equal_principal'));
      setLoanOrigination(String(pl.origination_date ?? cfg.period_end));
      setLoanGrace(String(pl.grace_periods ?? '0'));
      setLoanUpfrontFee(String(pl.upfront_fee ?? '0'));
      if (
        pl.provenance === 'sourced_contractual' ||
        pl.provenance === 'hypothetical_assumption' ||
        pl.provenance === 'user_supplied'
      ) {
        setLoanProvenance(pl.provenance);
      }
    }
    const cov = ver.covenants as Record<string, string>;
    if (cov.min_dscr) setCovDscr(String(cov.min_dscr));
    if (cov.min_interest_coverage) setCovIc(String(cov.min_interest_coverage));
    if (cov.max_debt_to_ebitda) setCovDebtEbitda(String(cov.max_debt_to_ebitda));
    if (cov.min_operating_cash) setCovMinCash(String(cov.min_operating_cash));

    const ds = (ver.existing_debt_schedule ?? {}) as Record<string, unknown>;
    setLeaseProvisional(Boolean(ds._lease_accounting_provisional));
    setLeasesInPrinInt(Boolean(ds.leases_already_in_principal_or_interest));
    const prinMap = (ds.principal_repayments ?? {}) as Record<string, { value?: string; provenance?: InputProvenance }>;
    const intMap = (ds.interest_payments ?? {}) as Record<string, { value?: string; provenance?: InputProvenance }>;
    const leaseMap = (ds.lease_obligations ?? {}) as Record<string, { value?: string; provenance?: InputProvenance }>;
    const dates = Array.from(
      new Set([...Object.keys(prinMap), ...Object.keys(intMap), ...Object.keys(leaseMap)])
    ).sort();
    setDebtRows(
      dates.map((d) => ({
        end: d,
        principal: prinMap[d]?.value != null ? String(prinMap[d].value) : '',
        interest: intMap[d]?.value != null ? String(intMap[d].value) : '',
        leases: leaseMap[d]?.value != null ? String(leaseMap[d].value) : '',
        provenance: prinMap[d]?.provenance ?? intMap[d]?.provenance ?? 'sourced_contractual',
      }))
    );

    const rc = ver.risk_and_collateral as Record<string, unknown>;
    if (rc.pd_basis) setPdBasis(String(rc.pd_basis));
    if (Array.isArray(rc.pd_values) && rc.pd_values.length > 0) {
      setPdPct(decimalToPercent(String(rc.pd_values[0])));
    }
    if (rc.collateral) {
      setLgdMode('collateral');
      const col = rc.collateral as Record<string, { value?: string }>;
      setCollMarketValue(String(col.market_value?.value ?? ''));
      setCollHaircutPct(decimalToPercent(String(col.haircut?.value ?? '0')));
      setCollCosts(String(col.recovery_costs?.value ?? '0'));
    } else if (Array.isArray(rc.lgd_values) && rc.lgd_values.length > 0) {
      setLgdMode('manual');
      setLgdPct(decimalToPercent(String(rc.lgd_values[0])));
    } else {
      setLgdMode('none');
    }

    const ec = ver.economics as Record<string, { value?: string } | undefined>;
    if (ec.cost_of_funds_rate?.value) setCofPct(decimalToPercent(ec.cost_of_funds_rate.value));
    if (ec.annual_operating_cost?.value) setOpexAnnual(ec.annual_operating_cost.value);
    if (ec.tax_rate?.value) setTaxPct(decimalToPercent(ec.tax_rate.value));
    if (ec.economic_capital_ratio?.value) setCapRatioPct(decimalToPercent(ec.economic_capital_ratio.value));
    if (ec.cost_of_capital_rate?.value) setCocPct(decimalToPercent(ec.cost_of_capital_rate.value));
    if (ec.target_raroc?.value) setTargetRarocPct(decimalToPercent(ec.target_raroc.value));
    if (ec.discount_rate?.value) setDiscPct(decimalToPercent(ec.discount_rate.value));
  }, []);

  const refreshCompany = useCallback(async (companyId: string) => {
    const [cfgPage, runPage, fcList] = await Promise.all([
      listCreditConfigs(companyId),
      listCreditRuns(companyId),
      listForecastRunsForCompany(companyId),
    ]);
    setConfigs(cfgPage.items);
    setRuns(runPage.items);
    setForecastRuns(fcList);
    if (cfgPage.items.length > 0) {
      setConfigId((prev) =>
        prev && cfgPage.items.some((c) => c.id === prev) ? prev : cfgPage.items[0].id
      );
    } else {
      setConfigId('');
      setConfigDetail(null);
      setReadiness(null);
    }
    if (runPage.items.length > 0) {
      setRunId((prev) =>
        prev && runPage.items.some((r) => r.id === prev) ? prev : runPage.items[0].id
      );
    } else {
      setRunId('');
      setRunDetail(null);
    }
  }, []);

  useEffect(() => {
    if (!company) return;
    setError('');
    refreshCompany(company.id).catch((e) =>
      setError(e instanceof Error ? e.message : 'Failed to load credit workspace')
    );
  }, [company, refreshCompany]);

  useEffect(() => {
    if (!configId) return;
    getCreditConfig(configId)
      .then((detail) => {
        setConfigDetail(detail);
        const ver =
          selectedVersion && detail.versions.some((v) => v.version === selectedVersion)
            ? selectedVersion
            : detail.current_version;
        setSelectedVersion(ver);
        hydrateFromVersion(detail, ver);
        return getCreditReadiness(configId, ver);
      })
      .then(setReadiness)
      .catch((e) =>
        setError(e instanceof Error ? e.message : 'Failed to load credit configuration')
      );
  }, [configId, selectedVersion, hydrateFromVersion]);

  useEffect(() => {
    if (!runId) return;
    getCreditRun(runId)
      .then(setRunDetail)
      .catch((e) => setError(e instanceof Error ? e.message : 'Failed to load assessment run'));
  }, [runId]);

  useEffect(() => {
    if (!activeJob || !['pending', 'running'].includes(activeJob.status)) return;
    const timer = window.setInterval(() => {
      getCreditJob(activeJob.id)
        .then((job) => {
          setActiveJob(job);
          if (job.status === 'completed' && job.result_json?.credit_assessment_run_id && company) {
            const newRunId = job.result_json.credit_assessment_run_id;
            setNotice(`Assessment completed (${newRunId.slice(0, 8)}).`);
            setRunId(newRunId);
            refreshCompany(company.id).catch(() => {});
          }
        })
        .catch(() => {});
    }, 1500);
    return () => window.clearInterval(timer);
  }, [activeJob, company, refreshCompany]);

  function buildDebtSchedulePayload(): Record<string, unknown> | null {
    if (debtRowsJson.trim()) {
      return JSON.parse(debtRowsJson) as Record<string, unknown>;
    }
    const prin: Record<string, unknown> = {};
    const intr: Record<string, unknown> = {};
    const lease: Record<string, unknown> = {};
    for (const row of debtRows) {
      if (!row.end.trim()) continue;
      const meta = (val: string, field: string) => ({
        value: val.trim(),
        methodology: `Annual debt schedule ${field}`,
        provenance: row.provenance,
      });
      if (row.principal.trim() !== '') prin[row.end] = meta(row.principal, 'principal');
      if (row.interest.trim() !== '') intr[row.end] = meta(row.interest, 'interest');
      if (row.leases.trim() !== '') lease[row.end] = meta(row.leases, 'lease obligation');
    }
    if (Object.keys(prin).length === 0 && Object.keys(intr).length === 0 && Object.keys(lease).length === 0) {
      return null;
    }
    return {
      principal_repayments: prin,
      interest_payments: intr,
      lease_obligations: lease,
      leases_already_in_principal_or_interest: leasesInPrinInt,
      source_note: 'Structured annual debt schedule entered in workspace',
    };
  }

  function buildPayload(includeHeader: boolean) {
    const years = Math.max(1, Math.round(Number(loanTenureMonths || '60') / 12));
    const pdDec = percentToDecimal(pdPct);
    const riskBlock: Record<string, unknown> | null =
      pdDec && lgdMode !== 'none'
        ? {
            pd_values: Array(years).fill(pdDec),
            pd_basis: pdBasis,
            lgd_values: lgdMode === 'manual' ? Array(years).fill(percentToDecimal(lgdPct)) : null,
            collateral:
              lgdMode === 'collateral' && collMarketValue
                ? {
                    market_value: { value: collMarketValue, methodology: 'Supplied collateral value', provenance: riskProvenance },
                    haircut: { value: percentToDecimal(collHaircutPct), methodology: 'Collateral haircut', provenance: riskProvenance },
                    recovery_costs: { value: collCosts || '0', methodology: 'Recovery cost assumption', provenance: riskProvenance },
                  }
                : null,
            discount_rates: Array(years).fill(percentToDecimal(discPct || '0')),
            provenance: riskProvenance,
          }
        : null;

    const existingVer = configDetail?.versions.find(
      (v) => v.version === (selectedVersion ?? configDetail.current_version)
    );
    const existingSchedMeta = (existingVer?.existing_debt_schedule ?? {}) as Record<string, unknown>;
    const carriedBorrowing = !includeHeader ? existingSchedMeta._borrowing_input ?? null : null;
    const carriedDirectMetrics = !includeHeader ? existingSchedMeta._direct_metrics ?? undefined : undefined;

    const base: Record<string, unknown> = {
      analysis_run_id: analysisRunId || existingVer?.analysis_run_id || null,
      forecast_run_id: forecastRunId || null,
      amount_unit: amountUnit,
      existing_debt_schedule: buildDebtSchedulePayload(),
      ...(carriedBorrowing ? { borrowing_input: carriedBorrowing } : {}),
      ...(carriedDirectMetrics ? { direct_metrics: carriedDirectMetrics } : {}),
      proposed_loan: loanPrincipal
        ? {
            principal: loanPrincipal,
            annual_interest_rate: percentToDecimal(loanRatePct),
            tenure_months: Number(loanTenureMonths),
            frequency: loanFrequency,
            origination_date: loanOrigination,
            grace_periods: Number(loanGrace || '0'),
            structure: loanStructure,
            upfront_fee: loanUpfrontFee || '0',
            provenance: loanProvenance,
          }
        : null,
      covenants: {
        min_dscr: covDscr,
        min_interest_coverage: covIc,
        max_debt_to_ebitda: covDebtEbitda,
        min_operating_cash: covMinCash || '0',
        forecast_includes_proposed_debt: false,
      },
      risk_and_collateral: riskBlock,
      economics:
        cofPct && opexAnnual
          ? {
              cost_of_funds_rate: { value: percentToDecimal(cofPct), methodology: 'Illustrative CoF', provenance: 'hypothetical_assumption' },
              annual_operating_cost: { value: opexAnnual, methodology: 'Illustrative OpEx', provenance: 'hypothetical_assumption' },
              tax_rate: taxPct ? { value: percentToDecimal(taxPct), methodology: 'Illustrative tax', provenance: 'hypothetical_assumption' } : null,
              economic_capital_ratio: capRatioPct ? { value: percentToDecimal(capRatioPct), methodology: 'Non-Basel capital', provenance: 'hypothetical_assumption' } : null,
              cost_of_capital_rate: cocPct ? { value: percentToDecimal(cocPct), methodology: 'Illustrative CoC', provenance: 'hypothetical_assumption' } : null,
              target_raroc: targetRarocPct ? { value: percentToDecimal(targetRarocPct), methodology: 'Target RAROC', provenance: 'hypothetical_assumption' } : null,
              discount_rate: discPct ? { value: percentToDecimal(discPct), methodology: 'Discount rate', provenance: 'hypothetical_assumption' } : null,
            }
          : null,
      lease_accounting_provisional: leaseProvisional,
      change_reason: changeReason || 'Analyst credit update',
    };
    if (includeHeader && company) {
      return {
        company_id: company.id,
        name: cfgName.trim(),
        scope: basis?.scope ?? 'consolidated',
        standard: basis?.standard ?? 'IND AS',
        currency: basis?.currency ?? company.reporting_currency ?? 'INR',
        period_end: period || loanOrigination,
        ...base,
      };
    }
    return base;
  }

  async function onCreateConfig() {
    if (!company || !canEdit) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const created = await createCreditConfig(buildPayload(true));
      setNotice(`Created configuration "${created.name}" (v${created.current_version}).`);
      setConfigId(created.id);
      setSelectedVersion(created.current_version);
      await refreshCompany(company.id);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to create configuration');
    } finally {
      setBusy(false);
    }
  }

  async function onSaveVersion() {
    if (!configId || !canEdit) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const ver = await appendCreditConfigVersion(configId, buildPayload(false));
      setNotice(`Saved immutable version v${ver.version} (unit: ${inputUnitLabel(ccy, ver.amount_unit ?? amountUnit)}).`);
      setSelectedVersion(ver.version);
      const detail = await getCreditConfig(configId);
      setConfigDetail(detail);
      setReadiness(await getCreditReadiness(configId, ver.version));
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to save new version');
    } finally {
      setBusy(false);
    }
  }

  async function onRunAssessment() {
    if (!configId || !canEdit) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const accepted = await submitCreditRun(configId, selectedVersion ?? undefined);
      setActiveJob({
        id: accepted.job_id,
        job_type: accepted.job_type,
        status: accepted.status as CreditJob['status'],
        progress: 0,
        error_message: null,
        payload_json: { config_id: configId, request: { version: accepted.version } },
        result_json: accepted.credit_assessment_run_id
          ? { credit_assessment_run_id: accepted.credit_assessment_run_id }
          : null,
      });
      setNotice(`Queued assessment job pinned to config v${accepted.version ?? 'latest'}.`);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to submit assessment');
    } finally {
      setBusy(false);
    }
  }

  if (!company) {
    return <Empty>Select a company to open Corporate Banking underwriting.</Empty>;
  }

  const ca = runDetail?.credit_assessment;
  const loan = runDetail?.loan_schedule;
  const aff = runDetail?.affordability;
  const risk = runDetail?.credit_risk;
  const pricing = runDetail?.pricing;
  const prof = pricing?.proposed_profitability;
  const rec = runDetail?.recommendation;
  const editingVer = selectedVersion ?? configDetail?.current_version ?? null;
  const runVer = runDetail?.evidence.config_version ?? null;
  const versionMismatch = editingVer != null && runVer != null && editingVer !== runVer;
  const ctxPeriod = runDetail?.period_end ?? configDetail?.period_end ?? period;
  const ctxScope = ca?.basis.scope ?? configDetail?.scope ?? basis?.scope ?? 'consolidated';
  const ctxStd = ca?.basis.standard ?? configDetail?.standard ?? basis?.standard ?? 'Unconfirmed';

  return (
    <section className="credit-shell" aria-label="Corporate Banking Workspace">
      <header className="credit-header">
        <div className="credit-header-title">
          <h1>{company.legal_name}</h1>
          <span className="credit-workspace-tag">Corporate banking</span>
          <span className="credit-header-meta">
            {human(ctxScope)} · {ctxStd} · {ccy}
            {ctxPeriod ? ` · Period ended ${dateLabel(ctxPeriod)}` : ''}
            {` · Display: ${resUnitInfo.label}`}
          </span>
        </div>
        <div className="credit-version-strip">
          <span>Editing: <strong>{editingVer != null ? `v${editingVer}` : 'New'}</strong></span>
          <span>Execute: <strong>{editingVer != null ? `v${editingVer}` : '—'}</strong></span>
          <span>Results: <strong>{runVer != null ? `v${runVer}` : 'None'}</strong></span>
          {!canEdit && <span className="prov-badge unavailable">Viewer · read-only</span>}
        </div>
      </header>

      <div className="credit-toolbar">
        <div className="credit-selectors">
          <label>
            Company
            <select value={company.id} onChange={(e) => onSelectCompany(e.target.value)}>
              {companies.map((c) => (
                <option key={c.id} value={c.id}>{c.legal_name}</option>
              ))}
            </select>
          </label>
          <label>
            Credit configuration
            <select value={configId} onChange={(e) => { setConfigId(e.target.value); setSelectedVersion(null); }}>
              <option value="">New configuration…</option>
              {configs.map((c) => (
                <option key={c.id} value={c.id}>{c.name} (v{c.current_version})</option>
              ))}
            </select>
          </label>
          {configDetail && (
            <label>
              Edit / execute version
              <select
                value={selectedVersion ?? configDetail.current_version}
                onChange={(e) => setSelectedVersion(Number(e.target.value))}
              >
                {configDetail.versions.map((v) => (
                  <option key={v.id} value={v.version}>
                    v{v.version} · {dateLabel(v.created_at)}
                  </option>
                ))}
              </select>
            </label>
          )}
          <label>
            Completed run (results)
            <select value={runId} onChange={(e) => setRunId(e.target.value)}>
              <option value="">No run selected</option>
              {runs.map((r) => (
                <option key={r.id} value={r.id}>
                  {dateLabel(r.created_at)} · {human(r.recommendation_status ?? r.aggregate_status)} · {r.id.slice(0, 8)}
                </option>
              ))}
            </select>
          </label>
        </div>
        <button
          type="button"
          className="credit-btn primary"
          disabled={!canEdit || !configId || busy}
          onClick={onRunAssessment}
        >
          Run v{editingVer ?? '—'} assessment
        </button>
      </div>

      {versionMismatch && (
        <div className="version-mismatch-banner" role="status">
          Editing <strong>config v{editingVer}</strong> while viewing completed run{' '}
          <code>{runDetail!.id.slice(0, 8)}</code> bound to immutable{' '}
          <strong>config v{runVer}</strong>. Displayed metrics and the Credit Memorandum remain strictly bound to v{runVer}.
        </div>
      )}

      {error && <div className="error-banner" role="alert">{error}</div>}
      {notice && <div className="job-banner no-print"><span>{notice}</span></div>}
      {activeJob && (
        <div className={`job-banner no-print ${activeJob.status === 'failed' ? 'failed' : ''}`}>
          <span>
            Job <code>{activeJob.id.slice(0, 8)}</code> · <strong>{human(activeJob.status)}</strong>{' '}
            ({activeJob.progress}%)
            {activeJob.payload_json?.request?.version != null
              ? ` · Pinned v${activeJob.payload_json.request.version}`
              : ''}
            {activeJob.error_message ? ` — ${activeJob.error_message}` : ''}
          </span>
          <span style={{ display: 'flex', gap: 6 }}>
            {['pending', 'running'].includes(activeJob.status) && (
              <button
                type="button"
                className="credit-btn"
                disabled={!canEdit}
                onClick={() => cancelCreditJob(activeJob.id).then(setActiveJob).catch((e) => setError(e.message))}
              >
                Cancel
              </button>
            )}
            {activeJob.status === 'failed' && (
              <button
                type="button"
                className="credit-btn"
                disabled={!canEdit}
                onClick={() => retryCreditJob(activeJob.id).then(setActiveJob).catch((e) => setError(e.message))}
              >
                Retry
              </button>
            )}
          </span>
        </div>
      )}

      <nav className="credit-subtabs" aria-label="Corporate banking sections">
        {TABS.map(([id, label]) => (
          <button
            type="button"
            key={id}
            className={tab === id ? 'active' : undefined}
            aria-current={tab === id ? 'page' : undefined}
            onClick={() => setTab(id)}
          >
            {label}
          </button>
        ))}
      </nav>

      {tab === 'overview' && (
        <div className="credit-shell" style={{ paddingTop: 0 }}>
          {!runDetail ? (
            <Empty>
              No completed credit assessment run selected. Configure terms in{' '}
              <strong>Loan setup &amp; schedule</strong> and click <strong>Run assessment</strong>.
            </Empty>
          ) : (
            <>
              <div
                className={`rec-banner ${
                  rec?.status === 'outside_illustrative_constraints'
                    ? 'alert'
                    : rec?.status === 'eligible_for_further_review'
                      ? 'ok'
                      : ''
                }`}
              >
                <div>
                  <strong>{human(rec?.status ?? runDetail.aggregate_status)}</strong>
                  {rec?.required_followup?.length
                    ? ` — ${rec.required_followup[0]}`
                    : rec?.supporting_reasons?.length
                      ? ` — ${rec.supporting_reasons[0]}`
                      : ''}
                </div>
                <div style={{ fontSize: 11 }}>
                  Results: <strong>v{runVer ?? '—'}</strong> · Autonomous approval: <strong>No</strong>
                </div>
              </div>

              <div className="credit-kpi-strip">
                <div className="credit-kpi" title={tip(loan?.terms.principal)}>
                  <small>Proposed Facility</small>
                  <strong>{loan ? money(loan.terms.principal) : 'Unavailable'}</strong>
                  <span>{loan ? `${formatPercentValue(loan.terms.annual_interest_rate)} · ${loan.terms.tenure_months}m` : 'Not configured'}</span>
                </div>
                <div className="credit-kpi">
                  <small>Borrower Profile</small>
                  <strong>{ca?.illustrative_tier ? human(ca.illustrative_tier) : human(runDetail.aggregate_status)}</strong>
                  <span>Score: {ca?.aggregate_score != null ? formatDecimal(ca.aggregate_score, 0, 2) : 'Unavailable'}</span>
                </div>
                <div className="credit-kpi" title={tip(runDetail.max_affordable_borrowing)}>
                  <small>Max Borrowing Capacity</small>
                  <strong>{money(runDetail.max_affordable_borrowing)}</strong>
                  <span>{human(runDetail.borrowing_capacity_status ?? 'Unavailable')}</span>
                </div>
                <div className="credit-kpi" title={tip(runDetail.total_expected_credit_loss)}>
                  <small>Expected Credit Loss</small>
                  <strong>{money(runDetail.total_expected_credit_loss, 3)}</strong>
                  <span>{human(risk?.status ?? 'Unavailable')}</span>
                </div>
                <div className="credit-kpi">
                  <small>Annualized RAROC</small>
                  <strong>{runDetail.raroc != null ? formatPercentValue(runDetail.raroc) : 'Unavailable'}</strong>
                  <span>Break-even: {formatPercentValue(runDetail.break_even_rate)}</span>
                </div>
                <div className="credit-kpi">
                  <small>Target RAROC Rate</small>
                  <strong>{formatPercentValue(runDetail.target_raroc_rate)}</strong>
                  <span>{formatBpsDiff(pricing?.spread_vs_target_raroc)}</span>
                </div>
              </div>

              <div className="credit-grid">
                <div className="credit-panel">
                  <h3>Material review priorities</h3>
                  {(rec?.required_followup ?? []).length > 0 ? (
                    <ul className="credit-list">
                      {rec!.required_followup.map((p) => <li key={p}>{p}</li>)}
                    </ul>
                  ) : (
                    <p className="modeling-meta">No material priorities flagged.</p>
                  )}
                  {(rec?.material_missing_inputs ?? []).length > 0 && (
                    <>
                      <h4>Missing material inputs</h4>
                      <ul className="credit-list">
                        {rec!.material_missing_inputs.map((m) => <li key={m}>{human(m)}</li>)}
                      </ul>
                    </>
                  )}
                </div>
                <div className="credit-panel">
                  <h3>Readiness &amp; provenance (editing v{readiness?.version ?? editingVer ?? '—'})</h3>
                  {readiness ? (
                    <>
                      <p className="modeling-meta">
                        Ready for full assessment:{' '}
                        <strong>{readiness.ready_for_full_assessment ? 'Yes' : 'No (partial / incomplete)'}</strong> ·
                        Declared input unit: <strong>{inputUnitLabel(ccy, readiness.amount_unit ?? amountUnit)}</strong>
                      </p>
                      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, marginBottom: 6 }}>
                        <ProvBadge provenance="sourced_contractual" />{' '}
                        <span style={{ fontSize: 11.5 }}>{readiness.provenance_summary.sourced_contractual ?? 0}</span>
                        <ProvBadge provenance="hypothetical_assumption" />{' '}
                        <span style={{ fontSize: 11.5 }}>{readiness.provenance_summary.hypothetical_assumption ?? 0}</span>
                      </div>
                      <ul className="credit-list">
                        {readiness.limitations.map((l) => <li key={l}>{l}</li>)}
                      </ul>
                    </>
                  ) : (
                    <p className="modeling-meta">Select a configuration to inspect readiness.</p>
                  )}
                </div>
              </div>
              <div className="disclosure-strip">
                {runDetail.disclosures.map((d, i) => <div key={i}>{d}</div>)}
              </div>
            </>
          )}
        </div>
      )}

      {tab === 'borrower' && (
        <div className="credit-shell" style={{ paddingTop: 0 }}>
          {!ca ? (
            <Empty>Run an assessment to inspect borrower creditworthiness and borrowing capacity.</Empty>
          ) : (
            <>
              <div className="credit-grid">
                <div className="credit-panel">
                  <h3>Eight financial assessment dimensions</h3>
                  <div className="credit-table-wrap">
                    <table className="credit-table">
                      <thead>
                        <tr>
                          <th>Dimension</th>
                          <th className="numeric">Weight</th>
                          <th>Status</th>
                          <th className="numeric">Score</th>
                          <th>Missing / Triggered</th>
                        </tr>
                      </thead>
                      <tbody>
                        {ca.dimensions.map((d) => (
                          <tr key={d.dimension}>
                            <td><strong>{human(d.dimension)}</strong></td>
                            <td className="numeric">{formatPercentValue(d.weight, 0)}</td>
                            <td>{human(d.status)}</td>
                            <td className="numeric">{d.score != null ? formatDecimal(d.score, 0, 2) : 'Unavailable'}</td>
                            <td>
                              {d.triggered_thresholds.join('; ')}
                              {d.missing_inputs.length > 0 && ` Missing: ${d.missing_inputs.map(human).join(', ')}`}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
                <div className="credit-panel">
                  <h3>Data quality (separate track)</h3>
                  <p style={{ fontSize: 12 }}>
                    Status: <strong>{human(ca.data_quality.status)}</strong> · DQ warnings:{' '}
                    <strong>{ca.data_quality.data_quality_warning_count}</strong> · Provisional:{' '}
                    <strong>{ca.data_quality.provisional_item_count}</strong> · Missing metrics:{' '}
                    <strong>{ca.data_quality.missing_metric_count}</strong>
                  </p>
                  <p style={{ fontSize: 12, marginTop: 4 }}>
                    Financial risk warnings: <strong>{ca.financial_risk_warning_count}</strong>
                    {ca.data_quality.lease_accounting_provisional && ' · Lease accounting provisional'}
                  </p>
                  {ca.data_quality.issues.length > 0 && (
                    <ul className="credit-list">
                      {ca.data_quality.issues.map((i) => <li key={i}>{i}</li>)}
                    </ul>
                  )}
                </div>
              </div>

              <div className="credit-panel">
                <h3>Debt capacity by constraint ({resUnitInfo.label})</h3>
                {ca.borrowing_capacity ? (
                  <>
                    <p className="modeling-meta">
                      Status: <strong>{human(ca.borrowing_capacity.status)}</strong> · Max affordable borrowing:{' '}
                      <strong title={tip(ca.borrowing_capacity.max_affordable_borrowing)}>
                        {money(ca.borrowing_capacity.max_affordable_borrowing)}
                      </strong> · Binding:{' '}
                      <strong>{ca.borrowing_capacity.binding_constraint ? human(ca.borrowing_capacity.binding_constraint) : 'Unavailable'}</strong> ·
                      Financing requirement: <strong>{money(ca.borrowing_capacity.financing_requirement)}</strong>
                    </p>
                    <div className="credit-table-wrap">
                      <table className="credit-table">
                        <thead>
                          <tr>
                            <th>Constraint</th>
                            <th>Scenario</th>
                            <th className="numeric">Threshold</th>
                            <th className="numeric">Limit ({resUnitInfo.label})</th>
                            <th>Status</th>
                            <th>Reason</th>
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
                              <td>{c.reason ?? '—'}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </>
                ) : (
                  <p className="modeling-meta">Borrowing capacity unavailable: existing debt schedules or borrowing inputs missing.</p>
                )}
              </div>
            </>
          )}
        </div>
      )}

      {tab === 'loan' && (
        <div className="credit-grid">
          <div className="credit-panel credit-form">
            <h3>Facility, covenants &amp; debt schedule ({editUnitText} → {editUnitInfo.label})</h3>
            <div className="credit-form-grid">
              <label>Configuration name<input disabled={!canEdit} value={cfgName} onChange={(e) => setCfgName(e.target.value)} /></label>
              <label>
                Declared input unit
                <select disabled={!canEdit} value={amountUnit} onChange={(e) => setAmountUnit(e.target.value as AmountUnit)}>
                  <option value="units">Exact currency units</option>
                  <option value="thousands">Thousands</option>
                  <option value="millions">Millions</option>
                  <option value="crores">Crores (INR)</option>
                  <option value="billions">Billions</option>
                </select>
              </label>
              <label>
                Reference forecast run
                <select disabled={!canEdit} value={forecastRunId} onChange={(e) => setForecastRunId(e.target.value)}>
                  <option value="">None (forecast unavailable)</option>
                  {forecastRuns.map((f) => <option key={f.id} value={f.id}>{f.label}</option>)}
                </select>
              </label>
              <label>
                Principal ({editUnitText})
                <input disabled={!canEdit} value={loanPrincipal} onChange={(e) => setLoanPrincipal(e.target.value)} />
                <span className="credit-input-hint">{editHint(loanPrincipal)}</span>
              </label>
              <label>Interest rate (%)<input disabled={!canEdit} value={loanRatePct} onChange={(e) => setLoanRatePct(e.target.value)} /></label>
              <label>Tenure (months)<input disabled={!canEdit} type="number" value={loanTenureMonths} onChange={(e) => setLoanTenureMonths(e.target.value)} /></label>
              <label>
                Frequency
                <select disabled={!canEdit} value={loanFrequency} onChange={(e) => setLoanFrequency(e.target.value)}>
                  <option value="annual">Annual</option>
                  <option value="semi_annual">Semi-annual</option>
                  <option value="quarterly">Quarterly</option>
                  <option value="monthly">Monthly</option>
                </select>
              </label>
              <label>
                Structure
                <select disabled={!canEdit} value={loanStructure} onChange={(e) => setLoanStructure(e.target.value)}>
                  <option value="equal_principal">Equal principal</option>
                  <option value="equal_payment">Equal payment</option>
                  <option value="interest_only_bullet">Interest-only bullet</option>
                </select>
              </label>
              <label>Origination date<input disabled={!canEdit} type="date" value={loanOrigination} onChange={(e) => setLoanOrigination(e.target.value)} /></label>
              <label>Grace periods<input disabled={!canEdit} type="number" value={loanGrace} onChange={(e) => setLoanGrace(e.target.value)} /></label>
              <label>
                Upfront fee ({editUnitText})
                <input disabled={!canEdit} value={loanUpfrontFee} onChange={(e) => setLoanUpfrontFee(e.target.value)} />
                <span className="credit-input-hint">{editHint(loanUpfrontFee)}</span>
              </label>
              <label>
                Loan provenance
                <select disabled={!canEdit} value={loanProvenance} onChange={(e) => setLoanProvenance(e.target.value as InputProvenance)}>
                  <option value="hypothetical_assumption">Hypothetical assumption</option>
                  <option value="sourced_contractual">Sourced contractual</option>
                  <option value="user_supplied">User supplied</option>
                </select>
              </label>
              <label>Min DSCR (×)<input disabled={!canEdit} value={covDscr} onChange={(e) => setCovDscr(e.target.value)} /></label>
              <label>Min interest cov (×)<input disabled={!canEdit} value={covIc} onChange={(e) => setCovIc(e.target.value)} /></label>
              <label>Max Debt/EBITDA (×)<input disabled={!canEdit} value={covDebtEbitda} onChange={(e) => setCovDebtEbitda(e.target.value)} /></label>
              <label>Min cash ({editUnitText})<input disabled={!canEdit} value={covMinCash} onChange={(e) => setCovMinCash(e.target.value)} /></label>
              <label>Change reason<input disabled={!canEdit} value={changeReason} onChange={(e) => setChangeReason(e.target.value)} /></label>
            </div>

            <label style={{ marginTop: 8, flexDirection: 'row', alignItems: 'center', gap: 6 }}>
              <input disabled={!canEdit} type="checkbox" checked={leaseProvisional} onChange={(e) => setLeaseProvisional(e.target.checked)} />
              Provisional Ind AS 116 lease accounting disclosure active
            </label>

            <h4>Existing annual debt schedule ({editUnitText}; blank = missing, 0 = explicit zero)</h4>
            <div className="credit-table-wrap">
              <table className="credit-table">
                <thead>
                  <tr>
                    <th>Period end</th>
                    <th>Principal</th>
                    <th>Interest</th>
                    <th>Leases</th>
                    <th>Provenance</th>
                    <th></th>
                  </tr>
                </thead>
                <tbody>
                  {debtRows.length === 0 ? (
                    <tr><td colSpan={6} style={{ color: 'var(--subtle)' }}>No existing debt schedule supplied (remains unavailable — never defaulted to zero).</td></tr>
                  ) : debtRows.map((row, idx) => (
                    <tr key={idx}>
                      <td><input className="credit-sched-input" disabled={!canEdit} type="date" value={row.end} onChange={(e) => setDebtRows((prev) => prev.map((r, i) => i === idx ? { ...r, end: e.target.value } : r))} /></td>
                      <td><input className="credit-sched-input" disabled={!canEdit} placeholder="Missing" value={row.principal} onChange={(e) => setDebtRows((prev) => prev.map((r, i) => i === idx ? { ...r, principal: e.target.value } : r))} /></td>
                      <td><input className="credit-sched-input" disabled={!canEdit} placeholder="Missing" value={row.interest} onChange={(e) => setDebtRows((prev) => prev.map((r, i) => i === idx ? { ...r, interest: e.target.value } : r))} /></td>
                      <td><input className="credit-sched-input" disabled={!canEdit} placeholder="Missing" value={row.leases} onChange={(e) => setDebtRows((prev) => prev.map((r, i) => i === idx ? { ...r, leases: e.target.value } : r))} /></td>
                      <td>
                        <select className="credit-sched-input" disabled={!canEdit} value={row.provenance} onChange={(e) => setDebtRows((prev) => prev.map((r, i) => i === idx ? { ...r, provenance: e.target.value as InputProvenance } : r))}>
                          <option value="sourced_contractual">Contractual</option>
                          <option value="hypothetical_assumption">Hypothetical</option>
                        </select>
                      </td>
                      <td><button type="button" className="credit-btn" disabled={!canEdit} onClick={() => setDebtRows((prev) => prev.filter((_, i) => i !== idx))}>×</button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 10, alignItems: 'center', marginTop: 6 }}>
              <button
                type="button"
                className="credit-btn"
                disabled={!canEdit}
                onClick={() => setDebtRows((prev) => [...prev, { end: '2026-03-31', principal: '', interest: '', leases: '', provenance: 'sourced_contractual' }])}
              >
                + Add year
              </button>
              <label style={{ flexDirection: 'row', alignItems: 'center', gap: 5 }}>
                <input disabled={!canEdit} type="checkbox" checked={leasesInPrinInt} onChange={(e) => setLeasesInPrinInt(e.target.checked)} />
                Leases already inside principal/interest
              </label>
            </div>

            <details className="credit-details" style={{ marginTop: 8 }}>
              <summary>Advanced JSON override (optional)</summary>
              <textarea disabled={!canEdit} rows={2} style={{ width: '100%' }} value={debtRowsJson} onChange={(e) => setDebtRowsJson(e.target.value)} placeholder='Optional raw existing_debt_schedule JSON override' />
            </details>

            <div className="credit-actions">
              <button type="button" className="credit-btn" disabled={!canEdit || busy} onClick={onCreateConfig}>
                Create new config
              </button>
              <button type="button" className="credit-btn primary" disabled={!canEdit || !configId || busy} onClick={onSaveVersion}>
                Save new version
              </button>
              <button type="button" className="credit-btn" disabled={!canEdit || !configId || busy} onClick={onRunAssessment}>
                Run v{editingVer ?? '—'} assessment
              </button>
            </div>
          </div>

          <div className="credit-panel">
            <h3>Amortization summary (run v{runVer ?? '—'} · {resUnitInfo.label})</h3>
            {loan ? (
              <>
                <dl className="memo-kv" style={{ gridTemplateColumns: 'repeat(2, minmax(0, 1fr))', marginBottom: 8 }}>
                  <div><dt>Total Principal</dt><dd title={tip(loan.total_principal)}>{money(loan.total_principal)}</dd></div>
                  <div><dt>Total Interest</dt><dd title={tip(loan.total_interest)}>{money(loan.total_interest)}</dd></div>
                  <div><dt>Peak Debt Service</dt><dd title={tip(loan.peak_debt_service)}>{money(loan.peak_debt_service)}</dd></div>
                  <div><dt>Reconciliation Diff</dt><dd>{money(loan.reconciliation_diff)}</dd></div>
                </dl>
                <svg viewBox="0 0 360 112" width="100%" aria-label="Principal vs interest chart" style={{ display: 'block', marginBottom: 8 }}>
                  {loan.annual_summary.map((yr, i) => {
                    const maxTot = Math.max(...loan.annual_summary.map((a) => Number(a.total_debt_service)), 1);
                    const pH = (Number(yr.principal) / maxTot) * 74;
                    const iH = (Number(yr.interest) / maxTot) * 74;
                    const w = Math.max(18, Math.floor(290 / Math.max(loan.annual_summary.length, 1)) - 10);
                    const x = 24 + i * (w + 10);
                    return (
                      <g key={yr.year_index}>
                        <rect x={x} y={86 - pH} width={w} height={pH} fill="#285e48" />
                        <rect x={x} y={86 - pH - iH} width={w} height={iH} fill="#8a5b24" />
                        <text x={x + w / 2} y={102} textAnchor="middle" fontSize="10" fill="#65736a">Y{yr.year_index}</text>
                      </g>
                    );
                  })}
                  <rect x="24" y="2" width="8" height="8" fill="#285e48" />
                  <text x="36" y="10" fontSize="9.5" fill="#505f57">Principal</text>
                  <rect x="92" y="2" width="8" height="8" fill="#8a5b24" />
                  <text x="104" y="10" fontSize="9.5" fill="#505f57">Interest</text>
                </svg>
                <div className="credit-table-wrap">
                  <table className="credit-table">
                    <thead>
                      <tr>
                        <th>Yr</th>
                        <th className="numeric">Opening</th>
                        <th className="numeric">Principal</th>
                        <th className="numeric">Interest</th>
                        <th className="numeric">Closing</th>
                      </tr>
                    </thead>
                    <tbody>
                      {loan.annual_summary.map((yr) => (
                        <tr key={yr.year_index}>
                          <td>Y{yr.year_index}</td>
                          <td className="numeric" title={tip(yr.opening_principal)}>{money(yr.opening_principal)}</td>
                          <td className="numeric" title={tip(yr.principal)}>{money(yr.principal)}</td>
                          <td className="numeric" title={tip(yr.interest)}>{money(yr.interest)}</td>
                          <td className="numeric" title={tip(yr.closing_principal)}>{money(yr.closing_principal)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            ) : (
              <p className="modeling-meta">Run an assessment with loan terms to view amortization.</p>
            )}
          </div>
        </div>
      )}

      {tab === 'affordability' && (
        <div className="credit-panel">
          <h3>Borrower affordability &amp; covenant assessment ({resUnitInfo.label})</h3>
          {!aff ? (
            <Empty>Run an assessment with a loan facility to inspect affordability.</Empty>
          ) : (
            <>
              <p className="modeling-meta">
                Status: <strong>{human(aff.status)}</strong>
                {aff.uncovered_loan_years.length > 0
                  ? ` · Uncovered loan years beyond forecast horizon: Y${aff.uncovered_loan_years.join(', Y')}`
                  : ''}
              </p>
              {aff.years.length > 0 ? (
                <div className="credit-table-wrap">
                  <table className="credit-table">
                    <thead>
                      <tr>
                        <th>Scenario</th>
                        <th>Period</th>
                        <th className="numeric">Existing DS</th>
                        <th className="numeric">Proposed DS</th>
                        <th className="numeric">Combined DS</th>
                        <th className="numeric">DSCR</th>
                        <th className="numeric">IC</th>
                        <th className="numeric">Debt/EBITDA</th>
                        <th className="numeric">Closing Cash</th>
                        <th>Breaches</th>
                      </tr>
                    </thead>
                    <tbody>
                      {aff.years.map((y, i) => (
                        <tr key={`${y.scenario_name}-${y.end}-${i}`}>
                          <td>{y.scenario_name}</td>
                          <td>{dateLabel(y.end)}</td>
                          <td className="numeric">{money(y.existing_debt_service)}</td>
                          <td className="numeric">{money(y.proposed_debt_service)}</td>
                          <td className="numeric">{money(y.combined_debt_service)}</td>
                          <td className="numeric">{y.dscr != null ? `${formatDecimal(y.dscr, 0, 2)}×` : 'Unavailable'}</td>
                          <td className="numeric">{y.interest_coverage != null ? `${formatDecimal(y.interest_coverage, 0, 2)}×` : 'Unavailable'}</td>
                          <td className="numeric">{y.debt_to_ebitda != null ? `${formatDecimal(y.debt_to_ebitda, 0, 2)}×` : 'Unavailable'}</td>
                          <td className="numeric">{money(y.closing_cash)}</td>
                          <td>{y.covenant_breaches.length ? y.covenant_breaches.map(human).join(', ') : 'None'}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <p className="modeling-meta">No scenario rows computed — missing existing debt schedule or forecast scenarios. Unavailable values are never displayed as zero.</p>
              )}
              <div className="disclosure-strip" style={{ marginTop: 10 }}>
                <div>{aff.disclaimer}</div>
                <div>CFADS remains a proxy where derived from forecasts; Ind AS 116 lease simplifications remain provisional.</div>
              </div>
            </>
          )}
        </div>
      )}

      {tab === 'risk' && (
        <div className="credit-shell" style={{ paddingTop: 0 }}>
          <div className="credit-panel">
            <h3>Expected credit loss (ECL) results (run v{runVer ?? '—'} · {resUnitInfo.label})</h3>
            {risk && risk.status === 'computed' && risk.multi_period_ecl ? (
              <>
                <div className="credit-kpi-strip" style={{ marginBottom: 10 }}>
                  <div className="credit-kpi"><small>Provenance</small><strong style={{ fontSize: 12 }}><ProvBadge provenance={risk.provenance} /></strong><span>Basis: {human(risk.pd_basis ?? '')}</span></div>
                  <div className="credit-kpi"><small>Cumulative PD</small><strong>{formatPercentValue(risk.multi_period_ecl.final_cumulative_pd)}</strong><span>Survival-adjusted</span></div>
                  <div className="credit-kpi" title={tip(risk.multi_period_ecl.total_undiscounted_el)}><small>Undiscounted ECL</small><strong>{money(risk.multi_period_ecl.total_undiscounted_el, 3)}</strong><span>LGD source: {human(risk.lgd_source ?? 'manual')}</span></div>
                  <div className="credit-kpi" title={tip(risk.multi_period_ecl.total_discounted_el)}><small>Discounted ECL</small><strong>{money(risk.multi_period_ecl.total_discounted_el, 3)}</strong><span>Simplified non-IFRS 9</span></div>
                </div>
                <div className="credit-table-wrap">
                  <table className="credit-table">
                    <thead>
                      <tr>
                        <th>Yr</th>
                        <th className="numeric">EAD ({resUnitInfo.label})</th>
                        <th className="numeric">Survival</th>
                        <th className="numeric">Marginal PD</th>
                        <th className="numeric">Cum PD</th>
                        <th className="numeric">LGD</th>
                        <th className="numeric">Undisc. EL ({resUnitInfo.label})</th>
                        <th className="numeric">Disc. EL ({resUnitInfo.label})</th>
                      </tr>
                    </thead>
                    <tbody>
                      {risk.multi_period_ecl.rows.map((r) => (
                        <tr key={r.period}>
                          <td>Y{r.period}</td>
                          <td className="numeric" title={tip(r.ead)}>{money(r.ead)}</td>
                          <td className="numeric">{formatPercentValue(r.survival_start)}</td>
                          <td className="numeric">{formatPercentValue(r.marginal_pd)}</td>
                          <td className="numeric">{formatPercentValue(r.cumulative_pd)}</td>
                          <td className="numeric">{formatPercentValue(r.lgd)}</td>
                          <td className="numeric" title={tip(r.undiscounted_el)}>{money(r.undiscounted_el, 3)}</td>
                          <td className="numeric" title={tip(r.discounted_el)}>{money(r.discounted_el, 3)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            ) : (
              <p className="modeling-meta">{risk?.reason ?? 'PD, LGD or collateral assumptions unavailable.'}</p>
            )}
          </div>

          <details className="credit-details credit-form">
            <summary>Edit PD, LGD &amp; collateral assumptions ({editUnitText})</summary>
            <div className="credit-radio-row">
              <label><input disabled={!canEdit} type="radio" checked={lgdMode === 'manual'} onChange={() => setLgdMode('manual')} /> Manual LGD</label>
              <label><input disabled={!canEdit} type="radio" checked={lgdMode === 'collateral'} onChange={() => setLgdMode('collateral')} /> Collateral-derived LGD</label>
              <label><input disabled={!canEdit} type="radio" checked={lgdMode === 'none'} onChange={() => setLgdMode('none')} /> Unavailable</label>
            </div>
            <div className="credit-form-grid">
              <label>
                PD basis
                <select disabled={!canEdit} value={pdBasis} onChange={(e) => setPdBasis(e.target.value)}>
                  <option value="conditional_hazard">Conditional hazard</option>
                  <option value="marginal">Marginal PD</option>
                  <option value="cumulative">Cumulative PD</option>
                </select>
              </label>
              <label>Annual PD (%)<input disabled={!canEdit || lgdMode === 'none'} value={pdPct} onChange={(e) => setPdPct(e.target.value)} /></label>
              {lgdMode === 'manual' && (
                <label>LGD (%)<input disabled={!canEdit} value={lgdPct} onChange={(e) => setLgdPct(e.target.value)} /></label>
              )}
              {lgdMode === 'collateral' && (
                <>
                  <label>Collateral value ({editUnitText})<input disabled={!canEdit} value={collMarketValue} onChange={(e) => setCollMarketValue(e.target.value)} /><span className="credit-input-hint">{editHint(collMarketValue)}</span></label>
                  <label>Haircut (%)<input disabled={!canEdit} value={collHaircutPct} onChange={(e) => setCollHaircutPct(e.target.value)} /></label>
                  <label>Recovery costs ({editUnitText})<input disabled={!canEdit} value={collCosts} onChange={(e) => setCollCosts(e.target.value)} /><span className="credit-input-hint">{editHint(collCosts)}</span></label>
                </>
              )}
              <label>
                Provenance
                <select disabled={!canEdit} value={riskProvenance} onChange={(e) => setRiskProvenance(e.target.value as InputProvenance)}>
                  <option value="hypothetical_assumption">Hypothetical assumption</option>
                  <option value="sourced_contractual">Sourced contractual</option>
                </select>
              </label>
            </div>
            <div className="credit-actions">
              <button type="button" className="credit-btn primary" disabled={!canEdit || !configId || busy} onClick={onSaveVersion}>Save new version</button>
            </div>
          </details>
        </div>
      )}

      {tab === 'pricing' && (
        <div className="credit-shell" style={{ paddingTop: 0 }}>
          {prof ? (
            <>
              <div className="credit-kpi-strip">
                <div className="credit-kpi"><small>Achieved RAROC</small><strong>{prof.raroc != null ? formatPercentValue(prof.raroc) : human(prof.raroc_status)}</strong><span>Basis: {human(prof.profit_basis)}</span></div>
                <div className="credit-kpi"><small>Target RAROC Rate</small><strong>{formatPercentValue(pricing?.target_raroc_rate)}</strong><span>Spread vs target: {formatBpsDiff(pricing?.spread_vs_target_raroc)}</span></div>
                <div className="credit-kpi"><small>Break-Even Rate</small><strong>{formatPercentValue(pricing?.break_even_rate)}</strong><span>Spread vs BE: {formatBpsDiff(pricing?.spread_vs_break_even)}</span></div>
                <div className="credit-kpi" title={tip(prof.total_risk_adjusted_profit)}><small>Risk-Adjusted Profit ({human(prof.profit_basis)})</small><strong>{money(prof.total_risk_adjusted_profit)}</strong><span>Non-Basel allocated cap</span></div>
                <div className="credit-kpi" title={tip(prof.total_economic_profit)}><small>Economic Profit</small><strong>{money(prof.total_economic_profit)}</strong><span>After capital charge</span></div>
              </div>

              <div className="credit-panel">
                <h3>Cumulative profitability waterfall ({resUnitInfo.label})</h3>
                {(() => {
                  const intInc = Number(prof.total_interest_income);
                  const feeInc = Number(prof.total_fee_income);
                  const fundExp = -Number(prof.total_funding_expense);
                  const opExp = -Number(prof.total_operating_expense);
                  const eclExp = -Number(prof.total_expected_credit_loss);
                  const rap = Number(prof.total_risk_adjusted_profit);
                  const preTax = intInc + feeInc + fundExp + opExp + eclExp;
                  const impliedTax = prof.profit_basis === 'after_tax' ? rap - preTax : 0;
                  const capCharge = prof.total_economic_profit != null ? Number(prof.total_economic_profit) - rap : null;

                  type WfRow = { label: string; delta: number | null; start: number; end: number; isTotal?: boolean; raw: string | null };
                  const steps: WfRow[] = [];
                  let run = 0;
                  const pushStep = (label: string, val: number, raw: string | null) => {
                    steps.push({ label, delta: val, start: run, end: run + val, raw });
                    run += val;
                  };
                  const pushTotal = (label: string, val: number | null, raw: string | null) => {
                    steps.push({ label, delta: null, start: 0, end: val ?? 0, isTotal: true, raw });
                    if (val != null) run = val;
                  };
                  pushStep('Interest income', intInc, prof.total_interest_income);
                  pushStep('Fee income', feeInc, prof.total_fee_income);
                  pushStep('Funding expense', fundExp, `-${prof.total_funding_expense}`);
                  pushTotal('Gross revenue less funding', intInc + feeInc + fundExp, String(intInc + feeInc + fundExp));
                  pushStep('Operating expense', opExp, `-${prof.total_operating_expense}`);
                  pushStep('Expected credit loss (ECL)', eclExp, `-${prof.total_expected_credit_loss}`);
                  pushTotal('Risk-adjusted pre-tax profit', preTax, String(preTax));
                  if (prof.profit_basis === 'after_tax') {
                    pushStep('Tax expense', impliedTax, String(impliedTax));
                  }
                  pushTotal(`Risk-adjusted ${human(prof.profit_basis).toLowerCase()} profit`, rap, prof.total_risk_adjusted_profit);
                  if (capCharge != null) {
                    pushStep('Capital charge (non-Basel)', capCharge, String(capCharge));
                  }
                  pushTotal('Economic profit', prof.total_economic_profit != null ? Number(prof.total_economic_profit) : null, prof.total_economic_profit);

                  const allPts = steps.flatMap((s) => [0, s.start, s.end]);
                  const minV = Math.min(...allPts);
                  const maxV = Math.max(...allPts, 1);
                  const span = Math.max(maxV - minV, 1);
                  const posPct = (v: number) => ((v - minV) / span) * 100;

                  return (
                    <div className="credit-table-wrap">
                      <table className="credit-table">
                        <thead>
                          <tr>
                            <th>Bridge line</th>
                            <th style={{ width: '34%' }}>Cumulative bridge</th>
                            <th className="numeric">Step ({resUnitInfo.label})</th>
                            <th className="numeric">Running total ({resUnitInfo.label})</th>
                          </tr>
                        </thead>
                        <tbody>
                          {steps.map((s) => {
                            const left = posPct(Math.min(s.start, s.end));
                            const width = Math.max(1.5, Math.abs(posPct(s.end) - posPct(s.start)));
                            const cls = s.isTotal ? 'total' : (s.delta ?? 0) < 0 ? 'neg' : '';
                            return (
                              <tr key={s.label} className={s.isTotal ? 'subtotal' : undefined}>
                                <td>{s.label}</td>
                                <td>
                                  <div className="wf-track">
                                    {s.raw != null && (
                                      <div className={`wf-bar ${cls}`} style={{ left: `${left}%`, width: `${width}%` }} />
                                    )}
                                  </div>
                                </td>
                                <td className="numeric" title={s.isTotal ? undefined : tip(s.raw)}>
                                  {s.isTotal ? '—' : money(s.raw)}
                                </td>
                                <td className="numeric" title={s.raw == null ? undefined : tip(String(s.end))}>
                                  {s.raw == null ? 'Unavailable' : money(String(s.end))}
                                </td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>
                  );
                })()}
                <p className="modeling-meta" style={{ marginTop: 8 }}>
                  Annualized RAROC uses average allocated capital compatible with total exposure-years.
                  Non-Basel allocated capital; simplified contractual-less-ECL accounting.
                </p>
              </div>
            </>
          ) : (
            <Empty>Pricing and RAROC unavailable — supply facility, PD/LGD and economics inputs.</Empty>
          )}

          <details className="credit-details credit-form">
            <summary>Edit bank economics &amp; pricing assumptions ({editUnitText})</summary>
            <div className="credit-form-grid">
              <label>Cost of funds (%)<input disabled={!canEdit} value={cofPct} onChange={(e) => setCofPct(e.target.value)} /></label>
              <label>Annual OpEx ({editUnitText})<input disabled={!canEdit} value={opexAnnual} onChange={(e) => setOpexAnnual(e.target.value)} /><span className="credit-input-hint">{editHint(opexAnnual)}</span></label>
              <label>Tax rate (%)<input disabled={!canEdit} value={taxPct} onChange={(e) => setTaxPct(e.target.value)} /></label>
              <label>Economic capital (%)<input disabled={!canEdit} value={capRatioPct} onChange={(e) => setCapRatioPct(e.target.value)} /></label>
              <label>Cost of capital (%)<input disabled={!canEdit} value={cocPct} onChange={(e) => setCocPct(e.target.value)} /></label>
              <label>Target RAROC (%)<input disabled={!canEdit} value={targetRarocPct} onChange={(e) => setTargetRarocPct(e.target.value)} /></label>
              <label>Discount rate (%)<input disabled={!canEdit} value={discPct} onChange={(e) => setDiscPct(e.target.value)} /></label>
            </div>
            <div className="credit-actions">
              <button type="button" className="credit-btn primary" disabled={!canEdit || !configId || busy} onClick={onSaveVersion}>Save new version</button>
            </div>
          </details>
        </div>
      )}

      {tab === 'memo' && (
        runDetail ? (
          <CreditMemorandum company={company} config={configDetail} run={runDetail} />
        ) : (
          <Empty>Select a completed credit assessment run to generate the print-ready Credit Memorandum.</Empty>
        )
      )}
    </section>
  );
}
