import { useCallback, useEffect, useRef, useState } from 'react';
import type { Basis, Company, User } from './api';
import { advisoryApi } from './advisory-api';
import type { Context, Feasibility, Group, Kind, VersionWrite } from './advisory-api';
import { Empty, EvidenceDrawer, Select } from './components';
import { dateLabel, human } from './format';
import { AdvisoryForm } from './advisory-form';
import { AdvisoryMemo } from './advisory-memo';
import {
  allocationTotal, canWriteAdvisory, constraintLabel, financingApplicability, isPareto, pendingJob,
  percent, statusLabels, versionCaption,
} from './advisory-format';
import {
  AllocationBar, Alternatives, amount, CandidatePanel, Comparison, ConstraintReview, CountStrip, DealPlot, kindNames,
  Ledger, MissingEvidence, State,
} from './advisory-results';
import './advisory.css';

type Resource<T> = { key: string; data?: T; error?: string };
const message = (error: unknown) => error instanceof Error ? error.message : 'Unable to complete the request.';
function useResource<T>(key: string, load: (signal: AbortSignal) => Promise<T>) {
  const [result, setResult] = useState<Resource<T>>({ key: '' });
  useEffect(() => {
    if (!key) return;
    const controller = new AbortController();
    load(controller.signal).then((data) => {
      if (!controller.signal.aborted) setResult({ key, data });
    }).catch((error) => {
      if (!controller.signal.aborted) setResult({ key, error: message(error) });
    });
    return () => controller.abort();
  }, [key]);
  return result.key === key ? result : { key };
}

type CandidateKey = { ordinal: number; group: Group };
const identity = (item: CandidateKey) => `${item.group}:${item.ordinal}`;
const pageSize = 8;
const kinds = Object.keys(kindNames) as Kind[];

function EvidenceContent({ version, run }: {
  version: Awaited<ReturnType<typeof advisoryApi.evidence>>;
  run: Awaited<ReturnType<typeof advisoryApi.run>>;
}) {
  const input = version.inputs.assessment;
  const snapshot = input && typeof input === 'object' && !Array.isArray(input) ? input : version.inputs;
  return <>
    <Ledger entries={[
      ['Run ID', <code>{run.id}</code>], ['Version ID', <code>{run.config_version_id}</code>],
      ['Financial basis', `${human(run.scope)} · ${run.standard ?? 'Unconfirmed'} · ${run.currency}`],
      ['Input unit', run.amount_unit], ['Opening period', dateLabel(run.period_end)],
      ['Engine', run.engine_version], ['Change reason', version.change_reason],
    ]} />
    <h3>Financial sources and assumptions</h3>
    <p>{typeof snapshot.assumptions === 'string' ? snapshot.assumptions : 'No assumption narrative available.'}</p>
    {Object.entries(version.source_snapshots).map(([name, value]) =>
      <details key={name}><summary>{human(name)} source snapshot</summary><pre>{JSON.stringify(value, null, 2)}</pre></details>)}
    <details><summary>Inputs and provenance</summary><pre>{JSON.stringify(version.inputs, null, 2)}</pre></details>
    <details><summary>Technical metadata</summary><Ledger entries={[
      ['Configuration hash', <code>{run.config_sha256}</code>], ['Input hash', <code>{run.input_sha256}</code>],
      ['Result hash', <code>{run.result_sha256}</code>],
    ]} /></details>
    <h3>Disclosures</h3><ul>{run.disclosures.map((item) => <li key={item}>{item}</li>)}</ul>
  </>;
}

export function AdvisoryWorkspace({ company, companies, onSelectCompany, user, period, basis }: {
  company: Company | null | undefined; companies: Company[]; onSelectCompany: (id: string) => void;
  user: User; period: string | null; basis: Basis | null;
}) {
  const [kind, setKind] = useState<Kind>('deal_structuring');
  const [memo, setMemo] = useState(false);
  const [configChoice, setConfigChoice] = useState('');
  const [versionChoice, setVersionChoice] = useState(0);
  const [runChoice, setRunChoice] = useState('');
  const [editor, setEditor] = useState<'new' | 'edit' | null>(null);
  const [revision, refresh] = useState(0);
  const [tick, poll] = useState(0);
  const [receipt, setReceipt] = useState<Awaited<ReturnType<typeof advisoryApi.submit>> | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [group, setGroup] = useState<Group>('deal');
  const [status, setStatus] = useState<Feasibility | '' | 'valid_allocations'>('valid_allocations');
  const [page, setPage] = useState(0);
  const [selected, setSelected] = useState<CandidateKey | null>(null);
  const [comparison, setComparison] = useState<CandidateKey[]>([]);
  const [drawer, setDrawer] = useState(false);
  const closeDrawer = useCallback(() => setDrawer(false), []);
  const handled = useRef(new Set<string>());
  const jobKeys = useRef(new Map<string, string>());
  const editorRef = useRef<HTMLDivElement>(null);
  const candidateRef = useRef<HTMLElement>(null);
  const canEdit = canWriteAdvisory(user.role);
  const baseKey = company ? `${company.id}:${kind}:${revision}` : '';
  const configs = useResource(baseKey, (signal) => advisoryApi.configs(company!.id, kind, signal));
  const runs = useResource(baseKey, (signal) => advisoryApi.runs(company!.id, kind, signal));
  const config = configs.data?.find((item) => item.id === configChoice) ?? configs.data?.[0];
  const configId = config?.id ?? '';
  const versions = useResource(configId ? `${configId}:${revision}` : '', (signal) => advisoryApi.versions(configId, signal));
  const version = versions.data?.find((item) => item.version === versionChoice) ?? versions.data?.[0];
  const inputKey = version ? `${version.id}:${revision}` : '';
  const inputs = useResource(inputKey && editor === 'edit' ? inputKey : '', (signal) => advisoryApi.version(configId, version!.version, signal));
  const readiness = useResource(inputKey, (signal) => advisoryApi.readiness(configId, version!.version, signal));
  const runId = runs.data?.find((item) => item.id === runChoice)?.id ?? runs.data?.find((item) => item.config_id === configId)?.id ?? runs.data?.[0]?.id ?? '';
  const bundle = useResource(runId, async (signal) => {
    const [run, diagnostics, frontier, picks] = await Promise.all([
      advisoryApi.run(runId, signal), advisoryApi.diagnostics(runId, signal), advisoryApi.frontier(runId, signal),
      advisoryApi.alternatives(runId, signal),
    ]);
    return { run, diagnostics, frontier, selections: picks.items };
  });
  const result = bundle.data;
  const run = result?.run;
  const validOnly = kind === 'corporate_financing' && status === 'valid_allocations';
  const financeRows = useResource(runId && kind === 'corporate_financing' ? runId : '',
    (signal) => advisoryApi.plot(runId, signal));
  const validRows = financeRows.data?.filter((item) => allocationTotal(item.allocation) === '1');
  const filteredCandidates = useResource(runId && !validOnly && !memo ? `${runId}:${group}:${status}:${page}` : '', (signal) =>
    advisoryApi.candidates(runId, {
      group, feasibility: status === 'valid_allocations' ? undefined : status || undefined, limit: pageSize, offset: page * pageSize,
    }, signal));
  const offset = page * pageSize;
  const candidates = validOnly ? { error: financeRows.error, data: validRows && {
    offset, total: validRows.length, items: validRows.slice(offset, offset + pageSize),
  } } : filteredCandidates;
  const plot = useResource(runId && kind === 'deal_structuring' && !memo ? runId : '',
    (signal) => advisoryApi.plot(runId, signal));
  const picks = [...new Map(result?.selections.map((pick) =>
    [`${pick.group}:${pick.candidate_ordinal}`, { group: pick.group, ordinal: pick.candidate_ordinal }])).values()];
  const pickDetails = useResource(runId && picks.length ? `${runId}:picks` : '', (signal) =>
    Promise.all(picks.map((pick) => advisoryApi.candidate(runId, pick.ordinal, pick.group, signal))));
  const distinctProceeds = new Map<string, CandidateKey>();
  if (result?.run.counts.feasible === 0) {
    for (const row of validRows ?? []) {
      if (row.net_funding != null && !distinctProceeds.has(row.net_funding)) distinctProceeds.set(row.net_funding, row);
      if (distinctProceeds.size === 2) break;
    }
  }
  const financeReview = [...distinctProceeds.values()];
  const financeReviewDetail = useResource(runId && financeReview.length ? `${runId}:review` : '',
    (signal) => Promise.all(financeReview.map((row) => advisoryApi.candidate(runId, row.ordinal, 'deal', signal))));
  const selectedKeys = comparison.length ? comparison : selected ? [selected] : [];
  const detailKeys = !memo && selectedKeys.length ? selectedKeys :
    result?.selections.length && (kind === 'counterfactual_credit' || kind === 'corporate_financing' || memo)
      ? result.selections.slice(0, kind === 'counterfactual_credit' ? 1 : 2).map((item) => ({ ordinal: item.candidate_ordinal, group: item.group }))
      : financeReview;
  const detailList = kind === 'counterfactual_credit' && runId
    ? [{ ordinal: 1, group: 'original' as const }, ...detailKeys.filter((item) => item.group !== 'original')]
    : detailKeys;
  const detailResource = useResource(runId && detailList.length ? `${runId}:${detailList.map(identity).join(',')}` : '',
    (signal) => Promise.all(detailList.map(({ ordinal, group: itemGroup }) => advisoryApi.candidate(runId, ordinal, itemGroup, signal))));
  const evidence = useResource(runId, (signal) => advisoryApi.evidence(runId, signal));
  const jobs = useResource(canEdit && configId ? `jobs:${revision}` : '', (signal) => advisoryApi.jobs(signal));
  const latestJob = jobs.data?.items.find((item) => item.job_type === 'advisory_run' && item.payload_json?.config_id === configId);
  const tracked = receipt?.config_id === configId ? receipt : null;
  const jobId = tracked?.job_id ?? latestJob?.id ?? '';
  const jobResource = useResource(jobId ? `${jobId}:${tick}` : '', (signal) => advisoryApi.job(jobId, signal));
  const job = jobResource.data ?? (latestJob?.id === jobId ? latestJob : undefined);
  const jobStatus = job?.status ?? tracked?.status;
  const runJob = jobResource.data?.result_json?.advisory_run_id;

  useEffect(() => {
    if (!jobId || !pendingJob(jobStatus)) return;
    const timer = window.setTimeout(() => poll((value) => value + 1), 1250);
    return () => window.clearTimeout(timer);
  }, [jobId, jobStatus, tick]);
  useEffect(() => {
    if (!runJob || !jobId || handled.current.has(jobId)) return;
    handled.current.add(jobId);
    if (jobResource.data?.payload_json?.config_id !== configId) return;
    setRunChoice((current) => current || runJob);
    refresh((value) => value + 1);
  }, [configId, jobId, jobResource.data, runJob]);
  useEffect(() => {
    setSelected(null); setComparison([]); setGroup('deal'); setStatus('valid_allocations'); setPage(0); setDrawer(false);
  }, [runId]);

  async function action(work: () => Promise<void>) {
    setBusy(true); setError('');
    try { await work(); } catch (problem) { setError(message(problem)); }
    finally { setBusy(false); }
  }
  const choose = (item: CandidateKey) => {
    setSelected(item);
    if (comparison.length) setComparison([]);
    requestAnimationFrame(() => candidateRef.current?.scrollIntoView({ block: 'nearest' }));
  };
  const toggleCompare = (item: CandidateKey) => {
    setComparison((current) => current.some((entry) => identity(entry) === identity(item))
      ? current.filter((entry) => identity(entry) !== identity(item))
      : current.length < 3 ? [...current, item] : current);
  };
  const changeKind = (value: Kind) => {
    setKind(value); setMemo(false); setConfigChoice(''); setVersionChoice(0); setRunChoice('');
    setEditor(null); setError(''); setReceipt(null);
  };
  const display = run ? `${human(run.scope)} · ${run.standard ?? 'Standard unconfirmed'} · ${run.currency} · ${dateLabel(run.period_end)}`
    : config ? `${human(config.scope)} · ${config.standard ?? 'Standard unconfirmed'} · ${config.currency} · ${dateLabel(config.period_end)}`
    : 'Choose or create an advisory configuration';
  const versionsShown = versionCaption(version?.version ?? null, job?.payload_json?.version ?? tracked?.version ?? null, run?.version ?? null);
  const mismatch = Boolean(run && version && run.config_version_id !== version.id);
  const assumptions = evidence.data?.inputs.assessment ?? evidence.data?.inputs;
  const narrative = assumptions && typeof assumptions === 'object' && !Array.isArray(assumptions) && typeof assumptions.assumptions === 'string'
    ? assumptions.assumptions : null;
  const demoLabel = run?.amount_unit.toLowerCase() === 'synthetic units' ? 'Synthetic demonstration'
    : run ? 'Hypothetical financing assumptions' : null;
  const reviewed = financeReviewDetail.data?.filter((item) => item.advisory_type === 'corporate_financing') ?? [];
  const context: Context = config && editor === 'edit' ? config : {
    company_id: company?.id ?? '', name: '', scope: basis?.scope === 'standalone' ? 'standalone' : 'consolidated',
    standard: basis?.standard ?? null, currency: company?.reporting_currency ?? '', amount_unit: 'units', period_end: period ?? '',
  };
  const save = (body: VersionWrite, header: Context) => action(async () => {
    if (editor === 'edit') {
      const next = await advisoryApi.append(configId, body);
      setVersionChoice(next.version);
    } else {
      const next = await advisoryApi.create({ ...header, ...body });
      setConfigChoice(next.id); setVersionChoice(next.current_version);
    }
    setEditor(null); refresh((value) => value + 1);
  });
  const execute = () => action(async () => {
    if (!version) return;
    let key = jobKeys.current.get(version.id);
    if (!key) { key = crypto.randomUUID(); jobKeys.current.set(version.id, key); }
    const accepted = await advisoryApi.submit(configId, version.version, key);
    jobKeys.current.delete(version.id);
    setReceipt(accepted); poll((value) => value + 1);
  });
  const visibleError = error || configs.error || runs.error || versions.error || readiness.error || bundle.error;

  return <section className="adv-shell" aria-label="Financial advisory workspace">
    <header className="adv-header no-print">
      <div><h1>{company?.legal_name ?? 'Financial advisory'}</h1><span>{display}{demoLabel && ` · ${demoLabel}`}</span></div>
      <div className="adv-version-strip">
        <span>Editing <strong>{versionsShown.editing}</strong></span>
        <span>Executing / last job <strong>{versionsShown.executing}</strong></span>
        <span>Results <strong>{versionsShown.results}</strong></span>
        {!canEdit && <strong className="adv-readonly">Viewer · read-only</strong>}
      </div>
    </header>
    <nav className="adv-tabs no-print" aria-label="Advisory views">
      {kinds.map((value) => <button type="button" className={value === kind && !memo ? 'is-active' : ''}
        aria-current={value === kind && !memo ? 'page' : undefined} key={value} onClick={() => changeKind(value)}>{kindNames[value]}</button>)}
      <button type="button" className={memo ? 'is-active' : ''} aria-current={memo ? 'page' : undefined}
        onClick={() => { setMemo(true); setEditor(null); }}>Advisory memorandum</button>
    </nav>
    <div className="adv-toolbar no-print">
      <Select label="Company" value={company?.id ?? ''} onChange={onSelectCompany}>
        {!companies.length && <option value="">No companies</option>}
        {companies.map((item) => <option key={item.id} value={item.id}>{item.legal_name}</option>)}
      </Select>
      <Select label="Advisory configuration" value={configId} onChange={(value) => {
        setConfigChoice(value); setVersionChoice(0); setEditor(null); setReceipt(null);
      }}>
        {!configs.data?.length && <option value="">No configuration</option>}
        {configs.data?.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
      </Select>
      <Select label="Edit / execute version" value={version ? String(version.version) : ''} onChange={(value) => {
        setVersionChoice(Number(value)); setEditor(null);
      }}>
        {!versions.data?.length && <option value="">No version</option>}
        {versions.data?.map((item) => <option key={item.id} value={item.version}>v{item.version} · {item.change_reason}</option>)}
      </Select>
      <Select label="Completed advisory run" value={runId} onChange={setRunChoice}>
        {!runs.data?.length && <option value="">No completed advisory run</option>}
        {runs.data?.map((item) => <option key={item.id} value={item.id}>
          v{item.version} · {dateLabel(item.created_at)} · {item.id.slice(0, 8)}
        </option>)}
      </Select>
      {canEdit && !memo && <div className="adv-inline adv-controls">
        <button type="button" className="text-button" disabled={!company || busy} onClick={() => {
          setEditor('new'); requestAnimationFrame(() => editorRef.current?.scrollIntoView({ block: 'nearest' }));
        }}>New configuration</button>
        <button type="button" className="quiet-button" disabled={!version || busy} onClick={() => {
          setEditor('edit'); requestAnimationFrame(() => editorRef.current?.scrollIntoView({ block: 'nearest' }));
        }}>Edit version</button>
        <button type="button" className="credit-btn primary" disabled={!version || busy || pendingJob(jobStatus)}
          onClick={execute}>Run {versionsShown.editing}</button>
      </div>}
    </div>
    {visibleError && <div className="error-banner no-print" role="alert">{visibleError}
      <button type="button" onClick={() => { setError(''); refresh((value) => value + 1); }}>Refresh</button></div>}
    {jobId && <div className="adv-job no-print" role="status">
      <span>Job {jobId.slice(0, 8)} · {human(jobStatus ?? 'pending')}{job && ` · ${job.progress}%`}
        {job?.cancel_requested_at && pendingJob(jobStatus) ? ' · Cancellation requested' : ''}</span>
      {job?.error_message && <span>{job.error_message}</span>}
      {jobResource.error && <span>{jobResource.error}</span>}
      {runJob && runJob !== runId && <button type="button" className="adv-link" onClick={() => setRunChoice(runJob)}>View completed run</button>}
      {canEdit && (job?.created_by === user.id || user.role === 'admin') ? <div className="adv-inline">
        {pendingJob(jobStatus) && !job?.cancel_requested_at && <button type="button" className="quiet-button" disabled={busy}
          onClick={() => action(async () => { await advisoryApi.cancel(jobId); poll((value) => value + 1); })}>Cancel job</button>}
        {jobStatus === 'failed' && <button type="button" className="quiet-button" disabled={busy}
          onClick={() => action(async () => { await advisoryApi.retry(jobId); poll((value) => value + 1); })}>Retry job</button>}
      </div> : null}
    </div>}
    {mismatch && <div className="adv-version-note no-print">Results are pinned to v{run!.version} · {run!.config_version_id.slice(0, 8)}. The editor is on v{version!.version} · {version!.id.slice(0, 8)}.</div>}
    {editor && canEdit && !memo && <div ref={editorRef} className="no-print">
      {editor === 'edit' && !inputs.data ? <Empty>{inputs.error ?? 'Loading editable version…'}</Empty> :
        <AdvisoryForm key={editor === 'edit' ? inputs.data!.id : `new-${kind}`} kind={kind} version={editor === 'edit' ? inputs.data! : null}
          context={context} onSave={save} onClose={() => setEditor(null)} busy={busy} />}
    </div>}
    {!runId && <Empty>{runs.data ? 'No completed advisory results. Select a configuration and run an assessment.' : 'Loading advisory history…'}</Empty>}
    {runId && !result && <Empty>{bundle.error || 'Loading completed advisory results…'}</Empty>}
    {result && memo && <AdvisoryMemo company={company?.legal_name ?? 'Company'} run={result.run} diagnostics={result.diagnostics}
      alternatives={result.selections} evidence={evidence.data ?? null} demoLabel={demoLabel}
      ready={Boolean(evidence.data && (kind !== 'corporate_financing' || financeRows.data) &&
        (!detailList.length || detailResource.data))} details={detailResource.data ?? []} />}
    {!memo && result && <div className="adv-results">
      <div className="adv-section-head"><h2>{kindNames[kind]}</h2>
        <button type="button" className="adv-link" onClick={() => setDrawer(true)}>Run evidence &amp; disclosures ↗</button></div>
      <CountStrip run={result.run} diagnostics={result.diagnostics} />
      {narrative && <p className="adv-assumption">{narrative}</p>}
      {kind === 'corporate_financing' && !result.run.counts.feasible && <section className="adv-finance-review">
        <h3>Funding and evidence to review</h3>
        {reviewed.length > 0 && <Ledger entries={reviewed.flatMap(({ summary, result: candidate }): [string, string][] => [
          [`Candidate #${summary.ordinal} net proceeds`, amount(result.run, summary.net_funding)],
          ...candidate.checks.filter((check) => check.name === 'net_funding' && check.status === 'fail')
            .map((check): [string, string] => [`Candidate #${summary.ordinal} funding shortfall`, amount(result.run, check.headroom?.replace(/^-/, ''))]),
        ])} />}
        {Object.entries(result.diagnostics.rejection_counts).length > 0 && <p>Rejection reasons · {
          Object.entries(result.diagnostics.rejection_counts).map(([name, count]) => `${constraintLabel(name)} (${count})`).join(' · ')
        }</p>}
        <MissingEvidence diagnostics={result.diagnostics} compact />
      </section>}
      {kind === 'deal_structuring' && <div className="adv-result-split">
        {plot.error ? <Empty>{plot.error}</Empty> : plot.data ? <DealPlot run={result.run} rows={plot.data}
          frontier={result.frontier} onSelect={choose} selected={selected?.ordinal ?? null} /> : <Empty>Loading plotted candidates…</Empty>}
        <Alternatives run={result.run} selections={result.selections} details={pickDetails.data ?? []}
          onSelect={(ordinal, pickGroup) => choose({ ordinal, group: pickGroup })} />
      </div>}
      {kind === 'counterfactual_credit' && detailResource.data && detailResource.data.length > 1 &&
        <section className="adv-comparison"><h3>Before and after</h3><Comparison run={result.run} items={detailResource.data} /></section>}
      {kind === 'counterfactual_credit' && <div className="adv-result-split">
        <ConstraintReview run={result.run} diagnostics={result.diagnostics} />
        <Alternatives run={result.run} selections={result.selections} details={pickDetails.data ?? []}
          onSelect={(ordinal, pickGroup) => choose({ ordinal, group: pickGroup })} />
      </div>}
      {kind === 'corporate_financing' && <Alternatives run={result.run} selections={result.selections} details={pickDetails.data ?? []}
        onSelect={(ordinal, pickGroup) => choose({ ordinal, group: pickGroup })} />}
      <section className="adv-candidate-ledger">
        <div className="adv-section-head"><div><h3>Candidate ledger</h3><small>Select up to three candidates to compare.</small></div>
          <div className="adv-inline">
            {kind === 'counterfactual_credit' && <Select label="Candidate group" value={group} onChange={(value) => { setGroup(value as Group); setPage(0); }}>
              <option value="deal">Contractual</option><option value="operational">Operational</option><option value="original">Original</option>
            </Select>}
            <Select label="Feasibility" value={validOnly ? status : status === 'valid_allocations' ? '' : status}
              onChange={(value) => { setStatus(value as typeof status); setPage(0); }}>
              {kind === 'corporate_financing' && <option value="valid_allocations">Valid allocations</option>}
              <option value="">All statuses</option>{Object.entries(statusLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </Select>
          </div></div>
        {candidates.error ? <Empty>{candidates.error}</Empty> : !candidates.data ? <Empty>Loading candidates…</Empty> :
          !candidates.data.items.length ? <Empty>No candidates match this filter.</Empty> : <>
          <div className="adv-table-scroll"><table className="credit-table">
            <thead><tr><th>Compare</th><th>Candidate</th><th>Feasibility</th>
              {kind === 'corporate_financing' && <th>Capital allocation</th>}
              <th className="numeric">Net funding</th><th className="numeric">Financing cost</th>
              <th className="numeric">Bank RAROC</th><th className="numeric">Economic profit</th>
              <th className="numeric">Expected loss</th>{kind === 'corporate_financing' && <th className="numeric">Dilution</th>}</tr></thead>
            <tbody>{candidates.data.items.map((item) => {
              const compared = comparison.some((entry) => identity(entry) === identity(item));
              const applicability = financingApplicability(item.allocation);
              return <tr key={identity(item)} className={selected && identity(selected) === identity(item) ? 'adv-selected-row' : undefined}>
                <td><input type="checkbox" aria-label={`Compare candidate ${item.ordinal}`} checked={compared} disabled={!compared && comparison.length >= 3}
                  onChange={() => toggleCompare(item)} /></td>
                <th scope="row"><button type="button" className="adv-link" onClick={() => choose(item)}>
                  {item.group === 'original' ? 'Original' : `#${item.ordinal}`}</button>
                  {isPareto(item.ordinal, result.frontier) && <small className="adv-pareto-text">Pareto</small>}</th>
                <td><State status={item.status} /></td>
                {kind === 'corporate_financing' && <td><AllocationBar allocation={item.allocation} /></td>}
                <td className="numeric" title={item.net_funding ?? undefined}>{amount(result.run, item.net_funding)}</td>
                <td className="numeric">{applicability.debt === false ? 'Not applicable' : amount(result.run, item.borrower_or_debt_cost)}</td>
                <td className="numeric" title={item.bank_raroc ?? undefined}>{applicability.loan === false ? 'Not applicable' : percent(item.bank_raroc)}</td>
                <td className="numeric">{applicability.loan === false ? 'Not applicable' : amount(result.run, item.bank_economic_profit)}</td>
                <td className="numeric">{applicability.loan === false ? 'Not applicable' : amount(result.run, item.expected_credit_loss)}</td>
                {kind === 'corporate_financing' && <td className="numeric">{applicability.equity === false ? 'Not applicable' : percent(item.dilution)}</td>}
              </tr>;
            })}</tbody>
          </table></div>
          <div className="adv-pager">
            <span>{candidates.data.offset + 1}–{candidates.data.offset + candidates.data.items.length} of {candidates.data.total}</span>
            <button type="button" className="quiet-button" disabled={!page} onClick={() => setPage((p) => p - 1)}>Previous</button>
            <button type="button" className="quiet-button" disabled={candidates.data.offset + candidates.data.items.length >= candidates.data.total}
              onClick={() => setPage((p) => p + 1)}>Next</button>
          </div>
        </>}
      </section>
      {detailList.length > 0 && <section ref={candidateRef} className="adv-comparison">
        <h3>{detailList.length > 1 ? 'Candidate comparison' : 'Candidate detail'}</h3>
        {detailResource.error ? <Empty>{detailResource.error}</Empty> :
          detailResource.data ? <>
            {kind !== 'counterfactual_credit' && detailResource.data.length > 1 && <Comparison run={result.run} items={detailResource.data} />}
            <div className="adv-comparison-grid">{detailResource.data.map((item) =>
              <CandidatePanel key={identity(item.summary)} run={result.run} details={item} compared={detailResource.data!.length > 1}
                onEvidence={() => setDrawer(true)} />)}</div></>
            : <Empty>Loading selected candidate details…</Empty>}
      </section>}
      {(kind !== 'corporate_financing' || result.run.counts.feasible > 0) && <MissingEvidence diagnostics={result.diagnostics} />}
    </div>}
    {!memo && readiness.data && <details className="adv-readiness no-print" open={!runId}>
      <summary>Editing readiness · v{version?.version} · {readiness.data.material_inputs_complete ? 'No configuration gaps flagged' : `${readiness.data.issues.length} items to review`}</summary>
      {readiness.data.issues.length ? <ul>{readiness.data.issues.map((issue, index) => <li key={index}>
        {issue.message}{issue.scenario ? ` · ${issue.scenario}` : ''}{issue.period_end ? ` · ${dateLabel(issue.period_end)}` : ''}</li>)}</ul>
        : <p>The engine still evaluates each candidate's constraints.</p>}
    </details>}
    <footer className="workspace-footer"><span>BankRisk · Financial advisory workspace</span>
      <span>{run ? `Advisory run ${run.id.slice(0, 8)} · v${run.version} · ${dateLabel(run.created_at)}` : 'No completed advisory run selected'}</span>
    </footer>
    {drawer && run && <EvidenceDrawer runId="" target={{ label: 'Advisory run evidence', observationIds: [] }} onClose={closeDrawer}>
      {evidence.data ? <EvidenceContent version={evidence.data} run={run} /> :
        <Empty>{evidence.error ?? 'Loading the immutable run evidence…'}</Empty>}
      {detailResource.data?.length ? <details><summary>Selected candidates and exact constraint identifiers</summary>
        <pre>{JSON.stringify(detailResource.data, null, 2)}</pre></details> : null}
    </EvidenceDrawer>}
  </section>;
}
