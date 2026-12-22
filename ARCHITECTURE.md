# Architecture

## Current foundation

The Python package runs from the repository root. backend/app/schemas/catalog.py reads config/financial_fields.yaml relative to its own location. PyYAML loads the list and Pydantic checks its structure before creating a read-only index. Duplicate codes would make lookups ambiguous and are rejected.

backend/app/schemas/financial.py defines immutable Company, Statement and Observation records. A statement holds company and document IDs and one active observation per metric code. The nested source identifies a PDF page or Excel cell. Corrections create a separate observation with a reference to the original.

Amounts use Decimal to preserve precision. The iso4217 package validates currency codes. Statement type controls dates and allowed metrics. Review status and accounting validation are independent. Structural checks do not establish financial accuracy, resolve UUIDs, prove fiscal labels or persist history.

## Local extraction

backend/app/extraction.py handles PDF layout, field mapping, period detection and normalization. workbook.py reuses the same record construction. scripts/ contains inventory, single report, batch and independent scoring commands. See [design](docs/extraction/EXTRACTION_DESIGN.md). The local exports are disposable except for analyst-created flags and reference data.

## Planned boundaries

Keep one Python backend with separate extraction, normalization, accounting checks and storage modules. Preserve reports on disk. PostgreSQL with SQLAlchemy and Alembic will eventually store metadata, observations, versions and review history. Gemini will handle optional peer discovery independently of extraction. FastAPI will expose services to React and TypeScript. None of these integrations is active.

See [financial definitions](DATA_DICTIONARY.md) and [milestones](PHASE_1.md).
