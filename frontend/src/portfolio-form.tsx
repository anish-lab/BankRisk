import { useState } from 'react';
import { human } from './format';
import type {
  FacilityInput,
  MonetaryBasis,
  PortfolioConfigWrite,
  PortfolioReadiness,
  PortfolioVersionDetail,
  Snapshot,
} from './portfolio-api';
import { portfolioUnitLabel } from './portfolio-format';

function emptyFacility(basis: MonetaryBasis, index: number): FacilityInput {
  return {
    facility_id: `FAC-${index + 1}`,
    borrower_id: `Borrower ${index + 1}`,
    group_id: null,
    sector: '',
    geography: '',
    money: { ...basis },
    kind: 'hypothetical',
    provenance: 'Analyst draft',
    assessment_ref: null,
    contract_ref: null,
    committed: '0',
    outstanding: '0',
    undrawn: '0',
    ead: null,
    maturity: null,
    repayment_structure: null,
    annual_rate: null,
    security: 'unsecured',
    risk: null,
  };
}

function readPd(f: FacilityInput): string {
  return f.risk?.pd?.[0]?.value ?? '';
}
function readLgd(f: FacilityInput): string {
  return f.risk?.lgd?.[0]?.value ?? '';
}

function withRiskCurve(f: FacilityInput, pdText: string, lgdText: string): FacilityInput {
  const pdTrim = pdText.trim();
  const lgdTrim = lgdText.trim();
  if (!pdTrim && !lgdTrim) return { ...f, risk: null };
  const horizon = f.risk?.horizon ?? { years: 1, pd_basis: 'conditional_hazard' as const };
  return {
    ...f,
    risk: {
      horizon,
      pd: pdTrim ? [{ value: pdTrim, source: 'manual', status: 'user_supplied', methodology: 'Manual PD input' }] : [],
      lgd: lgdTrim ? [{ value: lgdTrim, source: 'manual', status: 'user_supplied', methodology: 'Manual LGD input' }] : [],
    },
  };
}

export function PortfolioConfigForm({
  mode,
  initialName,
  version,
  readiness,
  canEdit,
  busy,
  onSave,
  onCancel,
}: {
  mode: 'new' | 'edit';
  initialName?: string;
  version?: PortfolioVersionDetail | null;
  readiness?: PortfolioReadiness | null;
  canEdit: boolean;
  busy: boolean;
  onSave: (payload: PortfolioConfigWrite) => Promise<void>;
  onCancel?: () => void;
}) {
  const rawPortfolio = (version?.portfolio ?? {}) as Record<string, unknown>;
  const initBasis: MonetaryBasis = {
    currency: version?.currency ?? 'INR',
    scale:
      (Array.isArray(rawPortfolio.facilities) &&
        (rawPortfolio.facilities[0] as FacilityInput | undefined)?.money?.scale) ||
      'crores',
  };
  const initFacilities: FacilityInput[] =
    Array.isArray(rawPortfolio.facilities) && rawPortfolio.facilities.length > 0
      ? (rawPortfolio.facilities as FacilityInput[])
      : [emptyFacility(initBasis, 0)];

  const [name, setName] = useState(initialName ?? '');
  const [valuationDate, setValuationDate] = useState(
    (rawPortfolio.valuation_date as string) ?? new Date().toISOString().slice(0, 10)
  );
  const [basis, setBasis] = useState<MonetaryBasis>(initBasis);
  const [facilities, setFacilities] = useState<FacilityInput[]>(initFacilities);
  const [changeReason, setChangeReason] = useState(
    mode === 'new' ? 'Initial portfolio configuration' : ''
  );
  const [showJson, setShowJson] = useState(false);
  const [jsonDraft, setJsonDraft] = useState(() =>
    JSON.stringify(version?.portfolio ?? {}, null, 2)
  );
  const [localError, setLocalError] = useState('');

  const updateFacility = (idx: number, patch: Partial<FacilityInput>) => {
    setFacilities((cur) => cur.map((f, i) => (i === idx ? { ...f, ...patch } : f)));
  };

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setLocalError('');
    if (!canEdit) return;
    if (mode === 'new' && !name.trim()) {
      setLocalError('Portfolio name is required.');
      return;
    }
    if (!changeReason.trim()) {
      setLocalError('Change reason is required to record an immutable version.');
      return;
    }
    let requestBody: Snapshot;
    if (showJson) {
      try {
        requestBody = JSON.parse(jsonDraft) as Snapshot;
      } catch {
        setLocalError('Advanced JSON is not valid JSON.');
        return;
      }
    } else {
      const cleaned = facilities.map((f) => ({
        ...f,
        money: { ...basis },
        group_id: f.group_id?.trim() || null,
        sector: f.sector?.trim() || null,
        geography: f.geography?.trim() || null,
        ead: f.ead?.trim() || null,
        maturity: f.maturity?.trim() || null,
        annual_rate: f.annual_rate?.trim() || null,
        assessment_ref: f.assessment_ref?.trim() || null,
        contract_ref: f.contract_ref?.trim() || null,
      }));
      requestBody = {
        ...rawPortfolio,
        valuation_date: valuationDate,
        facilities: cleaned,
      } as unknown as Snapshot;
    }
    await onSave({
      name: mode === 'new' ? name.trim() : undefined,
      request: requestBody,
      reporting_basis: basis,
      change_reason: changeReason.trim(),
    });
  }

  return (
    <div style={{ display: 'grid', gap: 14 }}>
      {readiness && (
        <section className="pf-section">
          <div className="pf-section-head">
            <h3>Readiness &amp; evidence diagnostics (v{readiness.version})</h3>
            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
              <span className={`pf-pill ${readiness.ready_for_complete_assessment ? 'ok' : 'warn'}`}>
                Complete EL: {readiness.ready_for_complete_assessment ? 'Ready' : 'Incomplete'}
              </span>
              <span className={`pf-pill ${readiness.ready_for_partial_assessment ? 'ok' : 'bad'}`}>
                Partial: {readiness.ready_for_partial_assessment ? 'Ready' : 'Blocked'}
              </span>
              <span className={`pf-pill ${readiness.ready_for_stress_testing ? 'ok' : 'warn'}`}>
                Stress: {readiness.ready_for_stress_testing ? 'Ready' : 'Limited'}
              </span>
              <span className={`pf-pill ${readiness.ready_for_optimization ? 'ok' : 'warn'}`}>
                Opt: {readiness.ready_for_optimization ? 'Ready' : 'Limited'}
              </span>
            </div>
          </div>
          {readiness.issues.length > 0 && (
            <div className="pf-table-wrap">
              <table className="pf-table">
                <thead>
                  <tr>
                    <th>Severity</th>
                    <th>Facility</th>
                    <th>Message</th>
                  </tr>
                </thead>
                <tbody>
                  {readiness.issues.map((issue, idx) => (
                    <tr key={`${issue.code}:${idx}`}>
                      <td>
                        <span className={`pf-pill ${issue.severity === 'blocker' ? 'bad' : issue.severity === 'warning' ? 'warn' : 'muted'}`}>
                          {human(issue.severity)}
                        </span>
                      </td>
                      <td>{issue.facility_id ?? 'Portfolio'}</td>
                      <td>{issue.message}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}

      <form className="pf-form" onSubmit={handleSubmit}>
        <div className="pf-section-head">
          <h3>
            {mode === 'new' ? 'Create private portfolio (v1)' : `Edit facility ledger (saves as new immutable version)`}
          </h3>
          <label className="pf-check">
            <input
              type="checkbox"
              checked={showJson}
              onChange={(e) => {
                if (e.target.checked) {
                  setJsonDraft(
                    JSON.stringify(
                      { ...rawPortfolio, valuation_date: valuationDate, facilities },
                      null,
                      2
                    )
                  );
                }
                setShowJson(e.target.checked);
              }}
            />
            Advanced JSON editor
          </label>
        </div>

        {localError && <div className="pf-banner pf-banner-error" role="alert">{localError}</div>}

        <div className="pf-form-grid">
          {mode === 'new' && (
            <label>
              Portfolio name
              <input value={name} onChange={(e) => setName(e.target.value)} disabled={!canEdit || busy} required />
            </label>
          )}
          <label>
            Valuation date
            <input type="date" value={valuationDate} onChange={(e) => setValuationDate(e.target.value)} disabled={!canEdit || busy} required />
          </label>
          <label>
            Currency
            <select
              value={basis.currency}
              onChange={(e) => setBasis({ ...basis, currency: e.target.value })}
              disabled={!canEdit || busy}
            >
              <option value="INR">INR</option>
              <option value="USD">USD</option>
              <option value="EUR">EUR</option>
              <option value="GBP">GBP</option>
            </select>
          </label>
          <label>
            Input monetary scale
            <select
              value={basis.scale}
              onChange={(e) => setBasis({ ...basis, scale: e.target.value })}
              disabled={!canEdit || busy}
            >
              <option value="units">Exact units</option>
              <option value="thousands">Thousands</option>
              <option value="millions">Millions</option>
              <option value="crores">Crores</option>
              <option value="billions">Billions</option>
            </select>
          </label>
        </div>
        <p className="pf-note">
          Input values below are stored as exact decimal strings in <strong>{basis.currency} {basis.scale}</strong> (displayed as <strong>{portfolioUnitLabel(basis)}</strong>). Leave unavailable risk fields blank — never enter zero for missing data.
        </p>

        {showJson ? (
          <label>
            PortfolioRequest JSON (uncommon schedules, collateral curves, FX quotes &amp; limits)
            <textarea
              rows={16}
              value={jsonDraft}
              onChange={(e) => setJsonDraft(e.target.value)}
              disabled={!canEdit || busy}
            />
          </label>
        ) : (
          <div style={{ display: 'grid', gap: 10 }}>
            <div className="pf-section-head">
              <h4>Facilities ({facilities.length})</h4>
              {canEdit && (
                <button
                  type="button"
                  className="pf-btn"
                  onClick={() => setFacilities((cur) => [...cur, emptyFacility(basis, cur.length)])}
                >
                  + Add facility
                </button>
              )}
            </div>
            {facilities.map((f, idx) => (
              <div className="pf-facility-card" key={`${f.facility_id}:${idx}`}>
                <div className="pf-section-head">
                  <strong>{f.facility_id || `Facility ${idx + 1}`} — {f.borrower_id || 'Unnamed borrower'}</strong>
                  {canEdit && facilities.length > 1 && (
                    <button
                      type="button"
                      className="pf-btn"
                      onClick={() => setFacilities((cur) => cur.filter((_, i) => i !== idx))}
                    >
                      Remove
                    </button>
                  )}
                </div>
                <div className="pf-form-grid">
                  <label>
                    Facility ID
                    <input value={f.facility_id} onChange={(e) => updateFacility(idx, { facility_id: e.target.value })} disabled={!canEdit || busy} />
                  </label>
                  <label>
                    Borrower ID
                    <input value={f.borrower_id} onChange={(e) => updateFacility(idx, { borrower_id: e.target.value })} disabled={!canEdit || busy} />
                  </label>
                  <label>
                    Group
                    <input value={f.group_id ?? ''} onChange={(e) => updateFacility(idx, { group_id: e.target.value })} disabled={!canEdit || busy} />
                  </label>
                  <label>
                    Sector
                    <input value={f.sector ?? ''} onChange={(e) => updateFacility(idx, { sector: e.target.value })} disabled={!canEdit || busy} />
                  </label>
                  <label>
                    Geography
                    <input value={f.geography ?? ''} onChange={(e) => updateFacility(idx, { geography: e.target.value })} disabled={!canEdit || busy} />
                  </label>
                  <label>
                    Classification
                    <select
                      value={f.kind}
                      onChange={(e) => updateFacility(idx, { kind: e.target.value as FacilityInput['kind'] })}
                      disabled={!canEdit || busy}
                    >
                      <option value="hypothetical">Hypothetical</option>
                      <option value="contractual">Contractual</option>
                      <option value="proposed">Proposed</option>
                    </select>
                  </label>
                  <label>
                    Committed ({basis.scale})
                    <input value={f.committed} onChange={(e) => updateFacility(idx, { committed: e.target.value })} disabled={!canEdit || busy} />
                  </label>
                  <label>
                    Outstanding ({basis.scale})
                    <input value={f.outstanding} onChange={(e) => updateFacility(idx, { outstanding: e.target.value })} disabled={!canEdit || busy} />
                  </label>
                  <label>
                    Undrawn ({basis.scale})
                    <input value={f.undrawn} onChange={(e) => updateFacility(idx, { undrawn: e.target.value })} disabled={!canEdit || busy} />
                  </label>
                  <label>
                    EAD ({basis.scale})
                    <input value={f.ead ?? ''} placeholder="Optional" onChange={(e) => updateFacility(idx, { ead: e.target.value })} disabled={!canEdit || busy} />
                  </label>
                  <label>
                    Maturity date
                    <input type="date" value={f.maturity ?? ''} onChange={(e) => updateFacility(idx, { maturity: e.target.value })} disabled={!canEdit || busy} />
                  </label>
                  <label>
                    Security
                    <select
                      value={f.security ?? ''}
                      onChange={(e) => updateFacility(idx, { security: (e.target.value || null) as FacilityInput['security'] })}
                      disabled={!canEdit || busy}
                    >
                      <option value="">Unclassified</option>
                      <option value="secured">Secured</option>
                      <option value="unsecured">Unsecured</option>
                    </select>
                  </label>
                  <label>
                    Annual rate (decimal)
                    <input value={f.annual_rate ?? ''} placeholder="e.g. 0.085" onChange={(e) => updateFacility(idx, { annual_rate: e.target.value })} disabled={!canEdit || busy} />
                  </label>
                  <label>
                    PD (decimal, blank if unknown)
                    <input
                      value={readPd(f)}
                      placeholder="e.g. 0.01"
                      onChange={(e) => updateFacility(idx, withRiskCurve(f, e.target.value, readLgd(f)))}
                      disabled={!canEdit || busy}
                    />
                  </label>
                  <label>
                    LGD (decimal, blank if unknown)
                    <input
                      value={readLgd(f)}
                      placeholder="e.g. 0.40"
                      onChange={(e) => updateFacility(idx, withRiskCurve(f, readPd(f), e.target.value))}
                      disabled={!canEdit || busy}
                    />
                  </label>
                  <label>
                    Provenance
                    <input value={f.provenance} onChange={(e) => updateFacility(idx, { provenance: e.target.value })} disabled={!canEdit || busy} />
                  </label>
                  <label>
                    Contract / Assessment ref
                    <input
                      value={f.kind === 'contractual' ? f.contract_ref ?? '' : f.assessment_ref ?? ''}
                      placeholder="Source reference"
                      onChange={(e) =>
                        updateFacility(
                          idx,
                          f.kind === 'contractual'
                            ? { contract_ref: e.target.value }
                            : { assessment_ref: e.target.value }
                        )
                      }
                      disabled={!canEdit || busy}
                    />
                  </label>
                </div>
              </div>
            ))}
          </div>
        )}

        <div className="pf-form-grid" style={{ alignItems: 'end' }}>
          <label style={{ gridColumn: 'span 2' }}>
            Immutable version change reason
            <input
              value={changeReason}
              onChange={(e) => setChangeReason(e.target.value)}
              disabled={!canEdit || busy}
              required
              placeholder="Explain the facility or assumption update"
            />
          </label>
          <div style={{ display: 'flex', gap: 6, justifyContent: 'flex-end' }}>
            {onCancel && (
              <button type="button" className="pf-btn" onClick={onCancel} disabled={busy}>
                Cancel
              </button>
            )}
            {canEdit && (
              <button type="submit" className="pf-btn pf-btn-primary" disabled={busy}>
                {mode === 'new' ? 'Create portfolio' : 'Save new version'}
              </button>
            )}
          </div>
        </div>
      </form>
    </div>
  );
}
