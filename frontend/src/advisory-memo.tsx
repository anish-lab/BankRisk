import type { ReactNode } from 'react';
import type { Alternative, CandidateDetail, Diagnostics, RunDetail, VersionDetail } from './advisory-api';
import { constraintLabel, financingApplicability, percent } from './advisory-format';
import { amount, kindNames, Ledger, State } from './advisory-results';
import { dateLabel, human } from './format';

export function AdvisoryMemo({ company, run, diagnostics, evidence, alternatives, details, demoLabel, ready }: {
  company: string; run: RunDetail; diagnostics: Diagnostics; evidence: VersionDetail | null;
  alternatives: Alternative[]; details: CandidateDetail[]; demoLabel: string | null; ready: boolean;
}) {
  const financing = details.find((item) => item.advisory_type === 'corporate_financing');
  const isFinancing = run.advisory_type === 'corporate_financing';
  const remediation = details.find((item) => item.advisory_type === 'counterfactual_credit' && 'candidate' in item.result);
  const assessment = evidence?.inputs.assessment;
  const scope = assessment && typeof assessment === 'object' && !Array.isArray(assessment) ? assessment : evidence?.inputs;
  const requirement = scope?.borrower;
  const financingRequirement = evidence?.inputs.requirement;
  const requirementInputs = (run.advisory_type === 'corporate_financing' ? financingRequirement : requirement);
  const fields = requirementInputs && typeof requirementInputs === 'object' && !Array.isArray(requirementInputs) ? requirementInputs : null;
  const target = fields?.minimum_net_funding ?? fields?.net_amount;
  const missing = Object.entries(diagnostics.missing_counts);
  const section = (title: string, children: ReactNode) => <section className="memo-section"><h3>{title}</h3>{children}</section>;
  return <>
    <div className="adv-section-head no-print adv-memo-toolbar">
      <h3>Advisory memorandum</h3>
      <button type="button" className="credit-btn primary" disabled={!ready} onClick={() => window.print()}>Print / Save as PDF (A4)</button>
    </div>
    <article className="memo-doc adv-memo" aria-label="Print-ready advisory memorandum">
      <header className="adv-memo-header"><p>BankRisk · Corporate advisory</p><h2>{company}</h2>
        <p>{kindNames[run.advisory_type]} · {human(run.scope)} · {run.standard ?? 'Unconfirmed standard'} · {run.currency}</p>
        <p>Period ended {dateLabel(run.period_end)} · Version {run.version}{demoLabel && ` · ${demoLabel}`}</p></header>
      {section('Executive summary', <p>{run.counts.feasible > 0
        ? `${run.counts.feasible} modeled candidates cleared all applied constraints.`
        : 'No evaluated candidate cleared all applied constraints.'} {run.counts.incomplete} incomplete · {run.counts.infeasible} infeasible · {run.counts.invalid} invalid.</p>)}
      {typeof target === 'string' && section('Financing requirement', <Ledger entries={[
        ['Required net funding', amount(run, target)],
        ...(typeof fields?.purpose === 'string' ? [['Purpose', fields.purpose] as [string, ReactNode]] : []),
      ]} />)}
      {section('Reporting context and source lineage', <Ledger entries={[
        ['Opening period', dateLabel(run.period_end)], ['Declared monetary unit', run.amount_unit], ['Engine', run.engine_version],
        ['Run', <code>{run.id}</code>], ['Configuration version', <code>{run.config_version_id}</code>],
        ['Configuration SHA-256', <code>{run.config_sha256}</code>],
        ...Object.entries(run.sources).map(([source, value]) => [
          human(source), value && typeof value === 'object' && !Array.isArray(value) ? <code>{String(value.id ?? '')}</code> : String(value),
        ] as [string, ReactNode]),
      ]} />)}
      {section('Search methodology and coverage', <p>Evaluated {run.evaluated} of {run.total_search_space} discrete candidates ({percent(diagnostics.coverage, 1)}).
        {run.truncated ? ' The search was truncated at its configured limit.' : ' The bounded search completed.'}</p>)}
      {alternatives.length > 0 && section('Selected alternatives', <ul>{alternatives.map((item, index) =>
        <li key={index}>{human(item.purpose)} · Candidate {item.candidate_ordinal}{item.binding_constraints.length ? ` · Binding: ${item.binding_constraints.map(human).join(', ')}` : ''}</li>
      )}</ul>)}
      {details.length > 0 && section('Borrower and bank trade-offs', <table className="credit-table">
        <thead><tr><th>Proposal</th><th>Net funding</th><th>{isFinancing ? 'Contractual debt cost' : 'Borrower financing cost'}</th>
          <th>Bank RAROC</th><th>Expected loss</th></tr></thead>
        <tbody>{details.map(({ summary: row }) => {
          const { debt, loan } = financingApplicability(row.allocation);
          return <tr key={`${row.group}-${row.ordinal}`}>
            <td>{row.group === 'original' ? 'Original' : `#${row.ordinal}`} · <State status={row.status} /></td>
            <td>{amount(run, row.net_funding)}</td><td>{debt === false ? 'Not applicable' : amount(run, row.borrower_or_debt_cost)}</td>
            <td>{loan === false ? 'Not applicable' : percent(row.bank_raroc)}</td>
            <td>{loan === false ? 'Not applicable' : amount(run, row.expected_credit_loss)}</td></tr>;
        })}</tbody></table>)}
      {run.advisory_type === 'counterfactual_credit' && (remediation || diagnostics.isolated_requirements.length > 0) &&
        section('Counterfactual remediation', <>
          {remediation && remediation.advisory_type === 'counterfactual_credit' && 'candidate' in remediation.result &&
          <p>Candidate {remediation.summary.ordinal} · {remediation.result.resolved.map(constraintLabel).join(' · ') || 'No constraints resolved'}</p>}
          {diagnostics.isolated_requirements.slice(0, 6).map((item, i) => <p key={i}>{human(item.action)} · {item.unit === 'rate fraction' ? percent(item.amount) : amount(run, item.amount)}{item.context ? ` · ${item.context}` : ''}</p>)}
        </>)}
      {financing?.advisory_type === 'corporate_financing' && section('Capital structure comparison', <Ledger entries={[
        ['Gross proceeds', amount(run, financing.result.gross_raised)], ['Net proceeds', amount(run, financing.result.net_usable_proceeds)],
        ['Ownership dilution', percent(financing.result.dilution)], ['Required investor return', percent(financing.result.equity?.required_return)],
        ['Residual debt', amount(run, financing.result.residual_debt_at_comparison_end)],
      ]} />)}
      {(missing.length > 0 || diagnostics.information_requests.length > 0) && section('Material missing information', <ul>
        {diagnostics.information_requests.length > 0
          ? diagnostics.information_requests.map((item) => <li key={item.code}>{item.evidence_requested}</li>)
          : missing.slice(0, 12).map(([label, count]) => <li key={label}>{constraintLabel(label)} · {count}</li>)}
        {diagnostics.information_requests.length === 0 && missing.length > 12 && <li>{missing.length - 12} additional items in run diagnostics.</li>}
      </ul>)}
      {section('Assumptions and limitations', <>
        {typeof scope?.assumptions === 'string' && <p>{scope.assumptions}</p>}
        <ul>{run.disclosures.map((disclosure) => <li key={disclosure}>{disclosure}</li>)}</ul>
      </>)}
      {section('Advisory conclusion', <p>{run.counts.feasible > 0
        ? 'Advance the selected modeled alternatives for analyst review and independent confirmation.'
        : 'Obtain the missing information and resolve binding constraints before drawing a financing conclusion.'} The outcome is non-autonomous.</p>)}
    </article>
  </>;
}
