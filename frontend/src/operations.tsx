import { useEffect, useState } from 'react';
import type { FormEvent } from 'react';
import { all, request } from './api';
import type { Company, Job, JobResult, ReportDocument, Run, User } from './api';
import { Empty, SectionTitle, Select, Status } from './components';
import { dateLabel, human } from './format';
import { LoadState, ResearchTitle, useRows } from './research';

type OpenRun = (run: string, company?: string) => void;
const message = (error: unknown) =>
  error instanceof Error ? error.message : 'The request failed.';
const active = (job: Job) =>
  job.status === 'pending' || job.status === 'running';
const jobStatus = (job: Job) =>
  job.cancel_requested_at && active(job)
    ? 'Cancellation requested'
    : human(job.status);

function useJobs(revision: number) {
  const [jobs, setJobs] = useState<Job[]>();
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    let timer: number | undefined;
    async function poll() {
      try {
        const data = await all<Job>('/jobs', {}, controller.signal);
        if (controller.signal.aborted) return;
        setJobs(data);
        setError('');
        if (data.some(active)) timer = window.setTimeout(poll, 2500);
      } catch (e) {
        if (!controller.signal.aborted) setError(message(e));
      }
    }
    void poll();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [revision]);
  return { jobs, error };
}

export function DocumentsView({
  company,
  user,
  onOpenRun,
}: {
  company?: Company;
  user: User;
  onOpenRun: OpenRun;
}) {
  const [revision, setRevision] = useState(0);
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState('');
  const [error, setError] = useState('');
  const [status, setStatus] = useState('all');
  const docs = useRows<ReportDocument>(
    company ? '/documents' : '',
    { company_id: company?.id },
    revision
  );
  const jobs = useJobs(revision);
  const writable = user.role === 'analyst' || user.role === 'admin';
  const documents = docs.rows ?? [];
  const docIds = new Set(documents.map((d) => d.id));
  const relevant =
    jobs.jobs?.filter(
      (j) =>
        (j.document_id && docIds.has(j.document_id)) ||
        (!j.document_id &&
          company &&
          j.payload_json?.company_ids?.includes(company.id))
    ) ?? [];
  const filtered = relevant.filter(
    (j) => status === 'all' || j.status === status
  );
  const refresh = () => setRevision((n) => n + 1);

  async function perform(operation: () => Promise<void>) {
    setBusy(true);
    setError('');
    setFeedback('');
    try {
      await operation();
      refresh();
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }
  function upload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!company || !writable) return;
    const form = event.currentTarget;
    const body = new FormData(form);
    if (!String(body.get('fiscal_year_label') ?? '').trim())
      body.delete('fiscal_year_label');
    void perform(async () => {
      const result = await request<{
        document: ReportDocument;
        duplicate_detected: boolean;
      }>(`/companies/${company.id}/documents`, { method: 'POST', body });
      setFeedback(
        result.duplicate_detected
          ? `${result.document.filename} is already in this workspace.`
          : `${result.document.filename} uploaded. Select Process in the report history to queue it.`
      );
      form.reset();
    });
  }
  function processReport(doc: ReportDocument) {
    if (!writable) return;
    void perform(async () => {
      await request<Job>('/jobs', {
        method: 'POST',
        body: JSON.stringify({
          job_type: 'pipeline',
          document_id: doc.id,
          idempotency_key: crypto.randomUUID(),
          payload_json: { company_ids: [doc.company_id] },
        }),
      });
      setFeedback(`Processing queued for ${doc.filename}.`);
    });
  }
  function action(job: Job, command: 'retry' | 'cancel') {
    if (!writable) return;
    void perform(async () => {
      await request(`/jobs/${job.id}/${command}`, { method: 'POST' });
      setFeedback(
        command === 'retry'
          ? 'Job queued for retry.'
          : 'Cancellation submitted. Running jobs stop at a safe processing boundary.'
      );
    });
  }
  function open(job: Job) {
    void perform(async () => {
      const result = await request<JobResult>(`/jobs/${job.id}/result`);
      if (!result.analysis_run_id) {
        setFeedback('This job produced an extraction snapshot.');
        return;
      }
      onOpenRun(result.analysis_run_id, company?.id);
    });
  }

  return (
    <section className="research-view">
      <ResearchTitle title="Documents & processing" meta={company?.legal_name}>
        <button type="button" className="quiet-button" onClick={refresh}>
          Refresh records
        </button>
      </ResearchTitle>
      {!company ? (
        <Empty>Select a company in Workspace to manage its reports.</Empty>
      ) : (
        <>
          {writable && (
            <form className="upload-strip" onSubmit={upload}>
              <label>
                Annual report
                <input type="file" name="file" accept=".pdf,.xlsx" required />
              </label>
              <label>
                Fiscal year label <small>Optional</small>
                <input
                  name="fiscal_year_label"
                  maxLength={32}
                  placeholder="FY2025"
                />
              </label>
              <button className="primary-button" disabled={busy}>
                Upload report
              </button>
            </form>
          )}
          {!writable && (
            <p className="footnote research-note">
              Viewer access includes report and processing history.
            </p>
          )}
          {feedback && (
            <p className="operation-feedback" role="status">
              {feedback}
            </p>
          )}
          {error && (
            <p className="error-banner" role="alert">
              {error}
            </p>
          )}
          <div className="document-ledger">
            <div className="operation-section">
              <SectionTitle
                title="Report history"
                meta={docs.rows && `${documents.length} reports`}
              />
              <LoadState load={docs} name="documents">
                {(rows) =>
                  rows.length ? (
                    <div className="table-wrap">
                      <table>
                        <thead>
                          <tr>
                            <th scope="col">Document</th>
                            <th scope="col">Fiscal year label</th>
                            <th scope="col">Added</th>
                            <th scope="col">Format</th>
                            {writable && <th scope="col">Action</th>}
                          </tr>
                        </thead>
                        <tbody>
                          {rows.map((doc) => (
                            <tr key={doc.id}>
                              <th scope="row">{doc.filename}</th>
                              <td>{doc.fiscal_year_label ?? '—'}</td>
                              <td>{dateLabel(doc.uploaded_at)}</td>
                              <td>
                                {doc.format.toUpperCase()}
                                {doc.page_count != null &&
                                  ` · ${doc.page_count} pages`}
                              </td>
                              {writable && (
                                <td>
                                  <button
                                    className="quiet-button"
                                    aria-label={`Process ${doc.filename}`}
                                    disabled={
                                      busy ||
                                      relevant.some(
                                        (job) =>
                                          job.document_id === doc.id &&
                                          active(job)
                                      )
                                    }
                                    onClick={() => processReport(doc)}
                                  >
                                    Process
                                  </button>
                                </td>
                              )}
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  ) : (
                    <Empty>No reports are recorded for this company.</Empty>
                  )
                }
              </LoadState>
            </div>
            <div className="operation-section">
              <ResearchTitle
                title="Processing history"
                meta={jobs.jobs && `${relevant.length} jobs`}
              >
                <Select label="Job status" value={status} onChange={setStatus}>
                  <option value="all">All statuses</option>
                  {[
                    'pending',
                    'running',
                    'completed',
                    'failed',
                    'cancelled',
                  ].map((s) => (
                    <option key={s} value={s}>
                      {human(s)}
                    </option>
                  ))}
                </Select>
              </ResearchTitle>
              {jobs.error && (
                <div className="error-banner" role="alert">
                  {jobs.error}
                  <button onClick={refresh}>Retry loading</button>
                </div>
              )}
              {!jobs.jobs && !jobs.error ? (
                <Empty>Loading processing history…</Empty>
              ) : !filtered.length ? (
                <Empty>No processing jobs match this selection.</Empty>
              ) : (
                <ul className="processing-list">
                  {filtered.map((job) => (
                    <li key={job.id}>
                      <div className="processing-head">
                        <div>
                          <strong>
                            {documents.find((d) => d.id === job.document_id)
                              ?.filename ?? 'Company analysis'}
                          </strong>
                          <small>
                            {human(job.job_type)} · {job.id.slice(0, 8)} ·{' '}
                            {dateLabel(job.created_at)}
                          </small>
                        </div>
                        <Status status={jobStatus(job)} />
                      </div>
                      <div className="job-progress">
                        <progress
                          aria-label={`${job.id.slice(0, 8)} processing progress`}
                          value={job.progress}
                          max="100"
                        />
                        <span>{job.progress}%</span>
                      </div>
                      <div className="processing-footer">
                        <small>
                          {job.attempt_count} / {job.attempt_limit} attempts
                          {job.next_attempt_at &&
                            active(job) &&
                            ` · Retry ${new Date(job.next_attempt_at).toLocaleString()}`}
                        </small>
                        <div className="row-actions">
                          {job.status === 'completed' &&
                            job.result_json?.analysis_run_id && (
                              <button
                                className="quiet-button"
                                disabled={busy}
                                onClick={() => open(job)}
                              >
                                Open analysis
                              </button>
                            )}
                          {writable && job.status === 'failed' && (
                            <button
                              className="quiet-button"
                              disabled={busy}
                              onClick={() => action(job, 'retry')}
                            >
                              Retry
                            </button>
                          )}
                          {writable &&
                            active(job) &&
                            !job.cancel_requested_at && (
                              <button
                                className="quiet-button"
                                disabled={busy}
                                onClick={() => action(job, 'cancel')}
                              >
                                Cancel
                              </button>
                            )}
                        </div>
                      </div>
                      {job.error_message && (
                        <small className="error-message">
                          {job.error_message}
                        </small>
                      )}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        </>
      )}
    </section>
  );
}

const companyFields = [
  ['display_name', 'Display name', 255],
  ['ticker', 'Ticker', 32],
  ['exchange', 'Exchange', 64],
  ['isin', 'ISIN', 12],
  ['country', 'Country', 100],
  ['sector', 'Sector', 128],
  ['industry', 'Industry', 128],
  ['reporting_currency', 'Reporting currency', 3],
] as const;

export function WorkspaceView({
  companies,
  company,
  user,
  selectedRun,
  onCompany,
  onOpenRun,
  onSaved,
}: {
  companies: Company[];
  company?: Company;
  user: User;
  selectedRun: string;
  onCompany: (id: string) => void;
  onOpenRun: OpenRun;
  onSaved: (company: Company) => void;
}) {
  const [query, setQuery] = useState('');
  const [editing, setEditing] = useState<'new' | 'edit' | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [feedback, setFeedback] = useState('');
  const docs = useRows<ReportDocument>('/documents');
  const runs = useRows<Run>('/analysis-runs');
  const writable = user.role !== 'viewer';
  const shown = companies.filter((c) =>
    [c.legal_name, c.display_name, c.ticker].some((text) =>
      text?.toLowerCase().includes(query.trim().toLowerCase())
    )
  );
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!writable || (editing === 'edit' && !company)) return;
    setBusy(true);
    setError('');
    setFeedback('');
    const data = Object.fromEntries(
      [...new FormData(event.currentTarget)].map(([key, value]) => [
        key,
        String(value).trim() || null,
      ])
    );
    if (data.reporting_currency)
      data.reporting_currency = data.reporting_currency.toUpperCase();
    if (data.isin) data.isin = data.isin.toUpperCase();
    try {
      const saved = await request<Company>(
        editing === 'edit' ? `/companies/${company!.id}` : '/companies',
        {
          method: editing === 'edit' ? 'PATCH' : 'POST',
          body: JSON.stringify(data),
        }
      );
      onSaved(saved);
      setEditing(null);
      setFeedback(`${saved.legal_name} saved.`);
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="research-view">
      <ResearchTitle
        title="Company workspace"
        meta={`${companies.length} companies`}
      >
        <label className="form-field">
          Find company
          <input
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Name or ticker"
          />
        </label>
        {writable && (
          <>
            <button
              className="quiet-button"
              onClick={() => {
                setEditing('new');
                setError('');
              }}
            >
              Add company
            </button>
            {company && (
              <button
                className="quiet-button"
                onClick={() => {
                  setEditing('edit');
                  setError('');
                }}
              >
                Edit selected company
              </button>
            )}
          </>
        )}
      </ResearchTitle>
      {feedback && (
        <p className="operation-feedback" role="status">
          {feedback}
        </p>
      )}
      {editing && writable && (
        <form
          className="company-form operation-section"
          key={`${editing}/${company?.id ?? ''}`}
          onSubmit={save}
        >
          <SectionTitle
            title={
              editing === 'edit'
                ? `Edit ${company?.legal_name}`
                : 'Add a company'
            }
          />
          <div className="company-form-grid">
            {editing === 'new' && (
              <label className="form-field">
                Legal name
                <input name="legal_name" maxLength={255} required />
              </label>
            )}
            {companyFields.map(([key, label, length]) => (
              <label key={key} className="form-field">
                {label}
                <input
                  name={key}
                  maxLength={length}
                  defaultValue={
                    editing === 'edit' ? (company?.[key] ?? '') : ''
                  }
                  pattern={
                    key === 'reporting_currency'
                      ? '[a-zA-Z]{3}'
                      : key === 'isin'
                        ? '[a-zA-Z0-9]{12}'
                        : undefined
                  }
                />
              </label>
            ))}
          </div>
          {error && (
            <p className="error-banner" role="alert">
              {error}
            </p>
          )}
          <div className="row-actions">
            <button className="primary-button" disabled={busy}>
              Save company
            </button>
            <button
              type="button"
              className="quiet-button"
              disabled={busy}
              onClick={() => setEditing(null)}
            >
              Cancel edit
            </button>
          </div>
        </form>
      )}
      <div className="analytic-split workspace-directory">
        <div>
          <SectionTitle title="Companies & report coverage" />
          {docs.error && (
            <div className="error-banner" role="alert">
              {docs.error}
              <button onClick={docs.retry}>Retry coverage</button>
            </div>
          )}
          {!shown.length ? (
            <Empty>No companies match your search.</Empty>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th scope="col">Company</th>
                    <th scope="col">Currency</th>
                    <th scope="col" className="numeric">
                      Reports
                    </th>
                    <th scope="col">Fiscal year labels</th>
                  </tr>
                </thead>
                <tbody>
                  {shown.map((c) => {
                    const reports = docs.rows?.filter(
                      (d) => d.company_id === c.id
                    );
                    const labels =
                      reports &&
                      [
                        ...new Set(
                          reports.flatMap((d) =>
                            d.fiscal_year_label ? [d.fiscal_year_label] : []
                          )
                        ),
                      ]
                        .sort()
                        .reverse();
                    return (
                      <tr
                        key={c.id}
                        className={c.id === company?.id ? 'selected-row' : ''}
                      >
                        <th scope="row">
                          <button
                            aria-pressed={c.id === company?.id}
                            className="ratio-link"
                            onClick={() => {
                              onCompany(c.id);
                              setEditing(null);
                            }}
                          >
                            {c.legal_name}
                          </button>
                          {c.ticker && (
                            <small>
                              {c.ticker}
                              {c.exchange && ` · ${c.exchange}`}
                            </small>
                          )}
                        </th>
                        <td>{c.reporting_currency ?? '—'}</td>
                        <td className="numeric">{reports?.length ?? '—'}</td>
                        <td>{labels?.length ? labels.join(', ') : '—'}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
          <p className="footnote research-note">
            Coverage counts stored reports. Fiscal-year labels appear only when
            recorded.
          </p>
        </div>
        <aside className="research-aside">
          <SectionTitle
            title="Analysis run history"
            meta={company?.legal_name}
          />
          <LoadState load={runs} name="analysis runs">
            {(items) => {
              const relevant = items.filter(
                (r) =>
                  !company ||
                  !r.parameters?.company_ids ||
                  r.parameters.company_ids.includes(company.id)
              );
              return relevant.length ? (
                <ul className="run-history">
                  {relevant.map((r) => (
                    <li
                      key={r.id}
                      className={r.id === selectedRun ? 'selected-row' : ''}
                    >
                      <div>
                        <strong>{dateLabel(r.created_at)}</strong>
                        <small>
                          {r.id.slice(0, 8)} ·{' '}
                          {r.parameters?.company_ids?.length ??
                            'Workspace-wide'}
                          {r.parameters?.company_ids && ' companies'}
                        </small>
                        <Status status={r.status} />
                      </div>
                      {r.status === 'completed' && (
                        <button
                          className="quiet-button"
                          onClick={() => onOpenRun(r.id, company?.id)}
                        >
                          Open analysis
                        </button>
                      )}
                    </li>
                  ))}
                </ul>
              ) : (
                <Empty>No analysis runs are recorded for this company.</Empty>
              );
            }}
          </LoadState>
        </aside>
      </div>
    </section>
  );
}
