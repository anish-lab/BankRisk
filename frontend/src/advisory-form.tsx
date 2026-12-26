import { useState } from 'react';
import type { FormEvent, ReactNode } from 'react';
import type { Context, Json, Kind, Snapshot, Sources, VersionDetail, VersionWrite } from './advisory-api';
import { decimalInput, percentEdit, percentInput } from './advisory-format';
import { human } from './format';

const structures = ['equal_principal', 'equal_payment', 'interest_only_bullet'];
const frequencies = ['monthly', 'quarterly', 'semi_annual', 'annual'];
const locks = ['principal', 'annual_interest_rate', 'tenure_months', 'structure', 'frequency',
  'grace_periods', 'collateral_share', 'upfront_fee', 'annual_commitment_fee'];
const instruments = ['loan', 'bond', 'equity'];
const manual = (value: string): Snapshot => ({ value, source: 'manual', status: 'user_supplied', methodology: 'Analyst-specified assumption' });

function object(value: Json | undefined): Snapshot {
  return value !== null && typeof value === 'object' && !Array.isArray(value) ? value : {};
}
function at(value: Snapshot, path: string): Json | undefined {
  return path.split('.').reduce<Json | undefined>((node, key) => object(node)[key], value);
}
function set(value: Snapshot, path: string, updated: Json | undefined): Snapshot {
  const [key, ...rest] = path.split('.');
  const result = { ...value };
  if (rest.length) result[key] = set(object(value[key]), rest.join('.'), updated);
  else if (updated === undefined) delete result[key];
  else result[key] = updated;
  return result;
}
const string = (value: Json | undefined) => typeof value === 'string' || typeof value === 'number' ? String(value) : '';

function redacted(value: Json): boolean {
  if (Array.isArray(value)) return value.some(redacted);
  if (value && typeof value === 'object') {
    if ('observation_id' in value && 'document_sha256' in value && !('document_path' in value)) return true;
    return Object.values(value).some(redacted);
  }
  return value === '[redacted local path]';
}

function initial(kind: Kind): Snapshot {
  const grid = { principal: { start: '' }, rate: { start: '' }, tenure_months: { start: '' } };
  const assessment = {
    grid, assumptions: '', borrower: { minimum_net_funding: '', maximum_requested_facility: '' },
    bank: { methodology: 'Analyst-defined illustrative underwriting thresholds' },
    forecast_excludes_facility: null, evaluation_limit: 100,
  };
  if (kind === 'deal_structuring') return assessment;
  if (kind === 'counterfactual_credit') return {
    assessment, original_terms: { principal: '', annual_interest_rate: '', tenure_months: '', structure: 'equal_principal', frequency: 'annual' },
    max_changes: 1, evaluation_limit: 100, locked: [],
  };
  return { assessment, requirement: { net_amount: '', comparison_years: 3, purpose: '', permitted: instruments,
    methodology: 'Analyst-specified financing comparison' }, allocation: { notional: '',
    loan: { start: '0' }, bond: { start: '0' }, equity: { start: '0' } }, evaluation_limit: 100 };
}

function finalize(input: Snapshot, kind: Kind, context: Context, isNew: boolean): Snapshot {
  const basis = { origination_date: context.period_end, amount_unit: context.amount_unit };
  let assessment: Snapshot = { ...(kind === 'deal_structuring' ? input : object(input.assessment)), ...basis };
  const risk = object(assessment.risk);
  const economics = object(assessment.economics);
  if (assessment.economics && Array.isArray(risk.pd_values) && Array.isArray(risk.lgd_values) && risk.pd_values.length && risk.lgd_values.length) {
    assessment = { ...assessment, economics: {
      ...economics,
      pd_values: Array.isArray(economics.pd_values) && economics.pd_values.length ? economics.pd_values : risk.pd_values,
      lgd_values: Array.isArray(economics.lgd_values) && economics.lgd_values.length ? economics.lgd_values : risk.lgd_values,
      pd_basis: economics.pd_basis ?? risk.pd_basis ?? 'conditional_hazard',
    } };
  }
  if (kind === 'deal_structuring') return assessment;
  if (kind === 'counterfactual_credit') {
    const original = { ...object(input.original_terms), origination_date: context.period_end,
      monetary_quantum: assessment.monetary_quantum ?? '0.01' };
    if (isNew) assessment = {
      ...assessment, grid: { principal: { start: originalValue(original, 'principal') },
        rate: { start: originalValue(original, 'annual_interest_rate') }, tenure_months: { start: originalValue(original, 'tenure_months') } },
    };
    return { ...input, assessment, original_terms: original };
  }
  const requirement: Snapshot = { ...object(input.requirement), amount_unit: context.amount_unit,
    date: context.period_end, currency: context.currency };
  const quote = object(input.loan_template);
  if (isNew) assessment = { ...assessment, grid: {
    principal: { start: string(at(input, 'allocation.notional')) },
    rate: { start: quote.annual_interest_rate ?? at(input, 'bond_quote.coupon_rate.value') ?? '0' },
    tenure_months: { start: quote.tenure_months ?? at(input, 'bond_quote.maturity_months') ?? '12' },
  }, borrower: { ...object(assessment.borrower), minimum_net_funding: '0' } };
  return { ...input, assessment, requirement, ...(input.loan_template ? { loan_template: { ...quote,
    principal: quote.principal ?? string(at(input, 'allocation.notional')), origination_date: context.period_end,
    monetary_quantum: assessment.monetary_quantum ?? '0.01' } } : {}) };
}

function originalValue(original: Snapshot, field: string): string {
  return string(original[field]);
}

type FieldOptions = { percent?: boolean; integer?: boolean; input?: boolean; optional?: boolean };
function MetricField({ label, saved, options, onChange }: {
  label: string; saved: string; options: FieldOptions; onChange: (value: Json | undefined) => void;
}) {
  const [text, setText] = useState(options.percent ? percentEdit(saved) : saved);
  return <label>{label}<input inputMode={options.integer ? 'numeric' : 'decimal'} value={text}
    onChange={(event) => {
      const value = event.target.value;
      setText(value);
      if (!value && options.optional) return onChange(undefined);
      const adjusted = options.percent ? percentInput(value) : decimalInput(value);
      onChange(options.input ? manual(adjusted) : options.integer && /^\d+$/.test(adjusted) ? Number(adjusted) : adjusted);
    }} /></label>;
}

export function AdvisoryForm({ kind, context, version, onSave, onClose, busy }: {
  kind: Kind; context: Context; version: VersionDetail | null;
  onSave: (body: VersionWrite, context: Context) => Promise<void>; onClose: () => void; busy: boolean;
}) {
  const [draft, setDraft] = useState<Snapshot>(() => version ? structuredClone(version.inputs) : initial(kind));
  const [header, setHeader] = useState(context);
  const [reason, setReason] = useState(version ? '' : 'Initial advisory configuration');
  const [sources, setSources] = useState<Sources>({
    analysis_run_id: version?.analysis_run_id ?? null,
    forecast_run_id: version?.forecast_run_id ?? null, credit_run_id: version?.credit_run_id ?? null,
  });
  const [technical, setTechnical] = useState('');
  const [epoch, setEpoch] = useState(0);
  const [warning, setWarning] = useState('');
  const [operation, setOperation] = useState({ name: '', scenario: '', date: '', margin: '', growth: '', receivable: '', inventory: '', payable: '', capex: '', equity: '' });
  const isNew = !version;
  const key = kind === 'deal_structuring' ? '' : 'assessment.';
  const update = (path: string, value: Json | undefined) => setDraft((old) => set(old, path, value));
  const number = (label: string, path: string, options: FieldOptions = {}) =>
    <MetricField key={`${path}-${epoch}`} label={label} saved={string(at(draft, options.input ? `${path}.value` : path))}
      options={options} onChange={(value) => update(path, value)} />;
  const select = (label: string, path: string, choices: string[]) =>
    <label key={path}>{label}<select value={string(at(draft, path)) || choices[0]} onChange={(e) => update(path, e.target.value)}>
      {choices.map((choice) => <option key={choice} value={choice}>{human(choice)}</option>)}</select></label>;
  const text = (label: string, path: string) =>
    <label key={path}>{label}<input value={string(at(draft, path))} onChange={(e) => update(path, e.target.value)} /></label>;
  const curveInput = (label: string, path: string) => {
    const raw = at(draft, path);
    return <label key={path}>{label}<input key={epoch} defaultValue={Array.isArray(raw) ? raw.map((entry) => percentEdit(string(entry))).join(', ') : ''}
      onChange={(event) => update(path, event.target.value.split(',').filter((part) => part.trim()).map(percentInput))} /></label>;
  };
  const flag = (label: string, path: string) =>
    <label className="adv-check" key={path}><input type="checkbox" checked={at(draft, path) === true} onChange={(e) => update(path, e.target.checked)} />{label}</label>;
  const choiceList = (label: string, path: string, choices: string[], fallback: string[] = []) => {
    const raw = at(draft, path);
    const selected = Array.isArray(raw) ? raw : fallback;
    return <fieldset className="adv-choices"><legend>{label}</legend>{choices.map((name) =>
      <label className="adv-check" key={name}><input type="checkbox" checked={selected.includes(name)}
        onChange={(e) => update(path, e.target.checked ? [...selected, name] : selected.filter((v) => v !== name))} />{human(name)}</label>
    )}</fieldset>;
  };
  const range = (label: string, path: string, options: FieldOptions = {}) =>
    <div className="adv-range" key={path}><strong>{label}</strong>
      {number('Start / fixed', `${path}.start`, options)}
      {number('End', `${path}.stop`, { ...options, optional: true })}
      {number('Step', `${path}.step`, { ...options, optional: true })}</div>;
  const fields = (values: ReactNode) => <div className="adv-fields">{values}</div>;
  const grid = (path: string) => <>
    {range('Principal', `${path}.principal`)}{range('Lending rate (%)', `${path}.rate`, { percent: true })}
    {range('Tenure (months)', `${path}.tenure_months`, { integer: true })}
    {choiceList('Repayment structures', `${path}.structures`, structures, ['equal_principal'])}
    {choiceList('Payment frequencies', `${path}.frequencies`, frequencies, ['annual'])}
    <details><summary>Grace, fees and collateral allocation</summary>
      {range('Grace periods', `${path}.grace_periods`, { integer: true })}
      {range('Upfront fees', `${path}.upfront_fee`)}{range('Annual commitment fees', `${path}.annual_commitment_fee`)}
      {range('Collateral share (%)', `${path}.collateral_share`, { percent: true, optional: true })}
    </details></>;
  const loanTerms = (prefix: string, principal: boolean) => fields(<>
    {principal && number('Proposed principal', `${prefix}.principal`)}
    {number('Fixed lending rate (%)', `${prefix}.annual_interest_rate`, { percent: true })}
    {number('Tenure (months)', `${prefix}.tenure_months`, { integer: true })}
    {select('Repayment structure', `${prefix}.structure`, structures)}
    {select('Payment frequency', `${prefix}.frequency`, ['annual', ...frequencies.slice(0, 3)])}
    {number('Grace periods', `${prefix}.grace_periods`, { integer: true, optional: true })}
    {number('Upfront fee', `${prefix}.upfront_fee`, { optional: true })}
    {number('Annual commitment fee', `${prefix}.annual_commitment_fee`, { optional: true })}
  </>);
  const operatingCases = Array.isArray(draft.operational_cases) ? draft.operational_cases : [];
  const addOperation = () => {
    const bits: Snapshot = {};
    for (const [id, code, isPercent] of [
      ['margin', 'operating_margin_before_depreciation', true], ['growth', 'revenue_growth', true],
      ['receivable', 'receivable_days', false], ['inventory', 'inventory_days', false],
      ['payable', 'payable_days', false], ['capex', 'capex_share', true],
    ] as const) {
      if (operation[id]) bits[code] = manual(isPercent ? percentInput(operation[id]) : decimalInput(operation[id]));
    }
    if (!operation.name.trim() || (Object.keys(bits).length && (!operation.scenario || !operation.date)) ||
        (!Object.keys(bits).length && !operation.equity)) return setWarning('Enter a case name and a dated operating change or equity contribution.');
    update('operational_cases', [...operatingCases, {
      name: operation.name, rationale: 'Hypothetical analyst intervention',
      overrides: Object.keys(bits).length ? { [operation.scenario]: { [operation.date]: bits } } : {},
      opening_equity: operation.equity ? manual(decimalInput(operation.equity)) : null,
    }]);
    setWarning('');
    setOperation({ name: '', scenario: '', date: '', margin: '', growth: '', receivable: '', inventory: '', payable: '', capex: '', equity: '' });
  };
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (redacted(draft)) return setWarning('Load the original authorized input snapshot before saving this version. Public evidence omits private fields.');
    if (!reason.trim()) return setWarning('Enter a change reason.');
    if (isNew && (!header.name.trim() || !header.period_end || !header.amount_unit.trim() || !/^[A-Z]{3}$/.test(header.currency)))
      return setWarning('Complete the configuration name, opening period, currency and input unit.');
    setWarning('');
    await onSave({ configuration: { advisory_type: kind, inputs: finalize(draft, kind, header, isNew) },
      change_reason: reason, sources }, header);
  };
  return <form className="adv-form no-print" onSubmit={submit}>
    <div className="adv-section-head"><h3>{version ? `New version from v${version.version}` : 'New configuration'}</h3>
      <button type="button" className="text-button" onClick={onClose}>Close editor</button></div>
    {isNew && fields(<>
      <label>Configuration name<input value={header.name} onChange={(e) => setHeader({ ...header, name: e.target.value })} /></label>
      <label>Reporting scope<select value={header.scope} onChange={(e) => setHeader({ ...header, scope: e.target.value as Context['scope'] })}>
        <option value="consolidated">Consolidated</option><option value="standalone">Standalone</option></select></label>
      <label>Accounting standard<input value={header.standard ?? ''} onChange={(e) => setHeader({ ...header, standard: e.target.value || null })} /></label>
      <label>Opening period<input type="date" value={header.period_end} onChange={(e) => setHeader({ ...header, period_end: e.target.value })} /></label>
      <label>Currency<input maxLength={3} value={header.currency} onChange={(e) => setHeader({ ...header, currency: e.target.value.toUpperCase() })} /></label>
      <label>Declared input unit<input value={header.amount_unit} onChange={(e) => setHeader({ ...header, amount_unit: e.target.value })} /></label>
    </>)}
    <div className="adv-editor-grid">
      <section>
        <h4>{kind === 'deal_structuring' ? 'Contract search' : kind === 'counterfactual_credit' ? 'Original facility' : 'Funding and instruments'}</h4>
        {kind === 'deal_structuring' && grid('grid')}
        {kind === 'counterfactual_credit' && <>{loanTerms('original_terms', true)}
          {choiceList('Locked terms', 'locked', locks)}
          <details><summary>Permitted contractual changes</summary>
            {!draft.permitted ? <button type="button" className="quiet-button" onClick={() => update('permitted', {
              principal: { start: string(at(draft, 'original_terms.principal')) }, rate: { start: string(at(draft, 'original_terms.annual_interest_rate')) },
              tenure_months: { start: string(at(draft, 'original_terms.tenure_months')) },
            })}>Enable replacement grid</button> : grid('permitted')}
          </details>
          <details><summary>Operational improvement cases ({operatingCases.length})</summary>
            <p>Changes are hypothetical and re-run the linked forecast.</p>
            <ul>{operatingCases.map((item, index) => <li key={index}>{string(object(item).name)}
              <button className="text-button" type="button" onClick={() => update('operational_cases', operatingCases.filter((_, i) => i !== index))}>Remove</button></li>)}</ul>
            {fields(([
              ['name', 'Case name'], ['scenario', 'Scenario'], ['date', 'Period end'], ['margin', 'Operating margin (%)'],
              ['growth', 'Revenue growth (%)'], ['receivable', 'Receivable days'], ['inventory', 'Inventory days'],
              ['payable', 'Payable days'], ['capex', 'Capex share (%)'], ['equity', 'Opening equity contribution'],
            ] as const).map(([id, label]) => <label key={id}>{label}<input type={id === 'date' ? 'date' : 'text'} value={operation[id]}
              onChange={(e) => setOperation({ ...operation, [id]: e.target.value })} /></label>))}
            <button type="button" className="quiet-button" onClick={addOperation}>Add operating case</button>
          </details>
        </>}
        {kind === 'corporate_financing' && <>
          {fields(<>{number('Required net funding', 'requirement.net_amount')}{number('Allocation notional', 'allocation.notional')}
            {text('Funding purpose', 'requirement.purpose')}{number('Comparison years', 'requirement.comparison_years', { integer: true })}</>)}
          {choiceList('Permitted instruments', 'requirement.permitted', instruments)}
          {instruments.map((instrument) => range(`${human(instrument)} allocation (%)`, `allocation.${instrument}`, { percent: true }))}
          <details><summary>Instrument terms and market access</summary>
            {fields(instruments.map((instrument) => select(`${human(instrument)} eligibility`, `requirement.eligibility.${instrument}`, ['unconfirmed', 'eligible', 'ineligible'])))}
            <h4>Bank loan</h4>
            {draft.loan_template ? loanTerms('loan_template', false) : <button type="button" className="quiet-button" onClick={() => update('loan_template', {
              annual_interest_rate: '', tenure_months: '', structure: 'equal_principal', frequency: 'annual',
            })}>Add loan terms</button>}
            <h4>Fixed-rate bond</h4>
            {draft.bond_quote ? fields(<>
              {number('Issue price (% of par)', 'bond_quote.issue_price', { percent: true, input: true })}
              {number('Coupon rate (%)', 'bond_quote.coupon_rate', { percent: true, input: true })}
              {number('Maturity (months)', 'bond_quote.maturity_months', { integer: true })}
              {number('Bond issuance cost', 'bond_quote.issuance_cost', { input: true })}
              {select('Coupon frequency', 'bond_quote.frequency', ['annual', ...frequencies.slice(0, 3)])}
              {select('Bond redemption', 'bond_quote.repayment', ['interest_only_bullet', 'equal_principal'])}
            </>) : <button type="button" className="quiet-button" onClick={() => update('bond_quote', {
              issue_price: manual(''), coupon_rate: manual(''), issuance_cost: manual(''), maturity_months: '', frequency: 'annual',
            })}>Add bond quote</button>}
            <h4>Primary equity</h4>
            {draft.equity_quote ? fields(<>
              {number('Pre-money valuation', 'equity_quote.pre_money', { input: true, optional: true })}
              {number('Existing shares', 'equity_quote.existing_shares', { input: true, optional: true })}
              {number('Issue price per share', 'equity_quote.issue_price_per_share', { input: true, optional: true })}
              {number('Equity issuance cost', 'equity_quote.issuance_cost', { input: true })}
              {number('Required investor return (%)', 'equity_quote.required_return', { percent: true, input: true, optional: true })}
            </>) : <button type="button" className="quiet-button" onClick={() => update('equity_quote', { issuance_cost: manual('') })}>Add equity assumptions</button>}
          </details>
        </>}
      </section>
      <section>
        <h4>Funding constraints and model inputs</h4>
        {fields(<>
          {kind !== 'corporate_financing' && number('Minimum net funding', `${key}borrower.minimum_net_funding`)}
          {number('Maximum requested facility', `${key}borrower.maximum_requested_facility`)}
          {number('Minimum DSCR (×)', `${key}borrower.min_dscr`, { optional: true })}
          {number('Minimum interest coverage (×)', `${key}borrower.min_interest_coverage`, { optional: true })}
          {number('Maximum leverage (×)', `${key}borrower.max_debt_to_ebitda`, { optional: true })}
          {number('Minimum cash buffer', `${key}borrower.min_operating_cash`, { optional: true })}
          {number('Minimum RAROC (%)', `${key}bank.min_raroc`, { percent: true, optional: true })}
          {number('Minimum economic profit', `${key}bank.min_economic_profit`, { optional: true })}
          {number('Maximum expected loss', `${key}bank.max_ecl`, { optional: true })}
          {number('Candidate limit', 'evaluation_limit', { integer: true })}
          {kind === 'counterfactual_credit' && number('Maximum changes per candidate', 'max_changes', { integer: true })}
          {kind === 'corporate_financing' && <>
            {number('Maximum ownership dilution (%)', 'max_dilution', { percent: true, optional: true })}
            {number('Maximum maturity concentration (%)', 'max_maturity_concentration', { percent: true, optional: true })}
            {number('Discount rate (%)', 'discount_rate', { input: true, percent: true, optional: true })}
            {select('Borrower tax treatment', 'tax_treatment', ['no_incremental_tax_effect', 'model_from_forecast'])}
          </>}
        </>)}
        {flag('Require adverse scenario', `${key}borrower.require_adverse`)}
        {flag('Baseline excludes proposed financing', `${key}forecast_excludes_facility`)}
        {text('Assumption description', `${key}assumptions`)}
        <details><summary>Source links and advanced assumptions</summary>
          {fields(Object.entries(sources).map(([id, value]) => <label key={id}>{human(id)}
            <input placeholder="Optional run UUID" value={value ?? ''} onChange={(e) => setSources({ ...sources, [id]: e.target.value || null })} />
          </label>))}
          {fields(<>
            {number('Required collateral coverage (%)', `${key}bank.min_collateral_coverage`, { percent: true, optional: true })}
            {number('Maximum exposure', `${key}bank.max_exposure`, { optional: true })}
          </>)}
          {at(draft, `${key}collateral`) ? fields(<>
            {number('Collateral market value', `${key}collateral.market_value`, { input: true })}
            {number('Recovery haircut (%)', `${key}collateral.haircut`, { input: true, percent: true })}
            {number('Recovery costs', `${key}collateral.recovery_costs`, { input: true })}
          </>) : <button type="button" className="quiet-button" onClick={() => update(`${key}collateral`, {
            market_value: manual(''), haircut: manual(''), recovery_costs: manual(''),
          })}>Add collateral assumptions</button>}
          <details><summary>Lender economics and credit risk</summary>
            {at(draft, `${key}risk`) ? fields(<>
              {text('Risk methodology', `${key}risk.methodology`)}
              {select('Risk provenance', `${key}risk.provenance`, ['illustrative', 'sourced'])}
              {select('PD basis', `${key}risk.pd_basis`, ['conditional_hazard', 'marginal', 'cumulative'])}
              {curveInput('Annual PD (%) · comma separated', `${key}risk.pd_values`)}
              {curveInput('Annual LGD (%) · comma separated', `${key}risk.lgd_values`)}
            </>) : <button type="button" className="quiet-button" onClick={() => update(`${key}risk`, {
              methodology: 'Illustrative analyst scenario', provenance: 'illustrative', pd_values: [], lgd_values: [],
            })}>Add illustrative risk assumptions</button>}
            {at(draft, `${key}economics`) ? fields(<>
              {number('Cost of funds (%)', `${key}economics.cost_of_funds_rate`, { input: true, percent: true })}
              {number('Annual operating cost', `${key}economics.annual_operating_cost`, { input: true })}
              {number('Lender tax rate (%)', `${key}economics.tax_rate`, { input: true, percent: true, optional: true })}
              {number('Economic capital ratio (%)', `${key}economics.economic_capital_ratio`, { input: true, percent: true, optional: true })}
              {number('Cost of capital (%)', `${key}economics.cost_of_capital_rate`, { input: true, percent: true, optional: true })}
            </>) : <button type="button" className="quiet-button" onClick={() => update(`${key}economics`, {
              cost_of_funds_rate: manual(''), annual_operating_cost: manual(''), pd_values: [], lgd_values: [],
            })}>Add lender economics</button>}
          </details>
          <details><summary>Authorized technical input snapshot</summary>
            <textarea aria-label="Authorized input JSON" value={technical} rows={7} onChange={(e) => setTechnical(e.target.value)} />
            <button type="button" className="quiet-button" onClick={() => setTechnical(JSON.stringify(draft, null, 2))}>Load current input</button>
            <button type="button" className="quiet-button" onClick={() => {
              try {
                const parsed: unknown = JSON.parse(technical);
                if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) throw new Error('An input object is required.');
                setDraft(parsed as Snapshot); setEpoch((current) => current + 1); setWarning('');
              } catch { setWarning('Enter a valid JSON input object.'); }
            }}>Apply input snapshot</button>
          </details>
        </details>
      </section>
    </div>
    {warning && <p role="alert" className="error-message">{warning}</p>}
    <div className="adv-form-footer">
      <label>Change reason<input value={reason} onChange={(e) => setReason(e.target.value)} /></label>
      <button type="submit" className="credit-btn primary" disabled={busy}>{version ? 'Save new version' : 'Create configuration'}</button>
    </div>
  </form>;
}
