# Roadmap

| Stage | Outcome | Status |
|---|---|---|
| Phase 1, M1 | Environment, financial contracts, catalogue and tests | Complete |
| Phase 1, M2 | PDF batch, review previews and XLSX reader | Implemented |
| Phase 1, M2.1 | Label recovery, review routing, expanded references and real format checks | Ready for review |
| Phase 1, M3A | Financial input preparation and eligibility | Implemented, awaiting review |
| Phase 1, M3B | Accounting validation and reconciliation | Complete, pushed on feature branch |
| Phase 1, M3C | Financial ratios engine (profitability, liquidity, leverage, coverage, efficiency) | Complete, committed locally |
| Phase 1, M3D | Working capital and cash flow analysis | Complete, committed locally |
| Phase 1, M3E | Multi-period trends and growth analysis | Complete, committed locally |
| Phase 1, M3F | Financial warnings and risk signals engine | Complete, committed locally |
| Phase 1, M3G | Peer comparison and analytical benchmarking | Complete, pushed on feature branch |
| Phase 1, M3H-1 | Database foundation (PostgreSQL 16, SQLAlchemy 2, Alembic, corpus importer) | Complete, committed locally |
| Phase 1, M3H-2 | Secure FastAPI backend foundation | Reviewed, committed locally |
| Phase 1, M3H-3 | Stage 3A–3G PostgreSQL engine integration and analytical REST APIs | Approved, committed locally |
| Phase 1, M3H-4 | Persistent worker execution | Approved, committed locally |
| Phase 1, M3H-5 | Frontend readiness and live API/worker integration | Approved, committed locally |
| Phase 1, M3H-6 | Design system, company research, document processing and workspace | Approved, committed locally |
| Phase 1, M3I | End-to-end verification, real-corpus parity and developer readiness | Approved, committed locally |
| Phase 1, M4–M7 | React/TypeScript frontend (Codex ownership) and end-to-end integration | Frontend scope covered in M3H-6 |
| Phase 1, M8 | End-to-end verification and measured accuracy | Planned |
| Phase 3, Block A | Forecast assumptions and linked three-statement Python model | Complete, committed locally (`0c83f06`) |
| Phase 3, Block B | Forecast readiness, scenarios, sensitivity and financing requirements | Complete, committed locally (`1be2126`) |
| Phase 3, Block C | DCF valuation, comparable multiples, sensitivity and readiness | Complete, committed locally (`e7b5613`) |
| Phase 3, Block D1 | Reference-company financial input remediation and local case | Complete, committed locally (`6f47e07`) |
| Phase 3, Block D2 | PostgreSQL persistence for forecast, scenarios, funding and valuation | Complete, committed locally (`afe090d`) |
| Phase 3, Block D3 | Forecast & valuation FastAPI endpoints, worker jobs and handoff | Complete, committed locally (`48da57c`) |
| Phase 3, Block D4 | Financial Modeling Workspace (React/TypeScript frontend) | Complete, committed locally (`568f787`) |
| Phase 3, Block D5 | End-to-end verification, parity & final quality gate | Complete, pushed (`803bcb3`) |
| Phase 4, Block A | Corporate creditworthiness, debt servicing & borrowing capacity | Complete, committed locally (`8d9f6ed`) |
| Phase 4, Block B | Loan structuring, amortization, borrower affordability & credit risk/ECL | Complete, committed locally (`7109c2b`) |
| Phase 4, Block C | Bank profitability, RAROC, risk-based pricing & credit recommendations | Complete, committed locally (`e796463`) |
| Phase 4, Block D1 | PostgreSQL persistence for corporate banking credit assessments | Complete, committed locally (`acc6f16`) |
| Phase 4, Block D2 | Corporate banking FastAPI endpoints, orchestration service & worker integration | Complete, committed locally (`ffb1b25`) |
| Phase 4, Block D3 | Corporate Banking Workspace & print-ready Credit Memorandum (frontend) | Complete, committed locally (`6f35cac`) |
| Phase 4, Block D4 | Final browser, monetary-unit, credit calculation and memorandum verification | Complete and approved |
| Phase 5, Block A | Bounded corporate deal search, hard constraints and feasible Pareto alternatives | Complete and approved |
| Phase 5, Block B | Counterfactual credit diagnostics, bounded deal changes and operational reforecasts | Complete and approved |
| Phase 5, Block C | Corporate loan, bond, equity and mixed financing comparison | Complete and approved |
| Phase 5, Block D1 | Versioned financial advisory configurations and immutable execution persistence | Complete and approved |
| Phase 5, Block D2 | Authenticated advisory API, queued execution and frontend handoff | Complete, committed locally (`fdeaee9`) |
| Phase 5, Block D3 | Deal structuring, counterfactual advisor, corporate financing and advisory memorandum workspace | Complete, committed locally (`fc4f13b`) |
| Phase 5, Block D4 | Advisory financial parity, end-to-end verification and printed memoranda | Complete, published (`36945e8`) |
| Phase 6, Block A | Corporate loan exposure, concentration, credit loss, portfolio profitability and maturity | Complete and approved |
| Phase 6, Block B | Deterministic economic stress, borrower transmission, scenario comparison and bounded sensitivity | Complete and approved |
| Phase 6, Block C | Bounded new lending allocation, hard constraints, stress resilience and Pareto alternatives | Complete and approved |
| Phase 6, Block D1 | Immutable portfolio, stress, sensitivity and optimization persistence on PostgreSQL | Complete and approved |
| Phase 6, Block D2 | Authenticated portfolio API, owner/admin privacy, PostgreSQL worker integration and handoff | Complete, committed locally (`173bc10`) |
| Phase 6, Block D3 | Institutional Portfolio Risk Workspace (overview, ledger, concentration, stress, optimization, A4 memo) | Refined and verified in Chromium |
| Phase 6, Block E | End-to-end portfolio verification, PostgreSQL parity, worker lifecycle and A4 memorandum | Published at `1320bf2` |
| Phase 7 | Further financial feature development | Explicitly deferred during interview preparation |

Each milestone depends on the preceding milestone and separate approval. See [acceptance criteria](PHASE_1.md).
