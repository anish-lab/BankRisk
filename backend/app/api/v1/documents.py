"""Document registration and validated upload APIs with SHA-256 deduplication."""

import hashlib
import io
import os
import re
import stat
import tempfile
import zipfile
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.api.deps import (
    get_current_user,
    get_db,
    get_settings,
    require_roles,
    serialize_mutation,
)
from backend.app.core.config import Settings
from backend.app.core.errors import (
    BadRequestError,
    ConflictError,
    NotFoundError,
    PayloadTooLargeError,
)
from backend.app.db.models import Company, Document, User
from backend.app.db.repository import register_document
from backend.app.schemas.api import (
    DocumentResponse,
    DocumentUploadResponse,
    PageResponse,
)

router = APIRouter(tags=["documents"])

ALLOWED_FORMATS = {
    ".pdf": ("pdf", b"%PDF-"),
    ".xlsx": ("xlsx", b"PK\x03\x04"),
}
_PDF_HEADER_RE = re.compile(rb"^%PDF-\d\.\d")
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._ -]+")


def _safe_filename(raw_name: str | None) -> str:
    if not raw_name:
        raise BadRequestError("Uploaded file must include a filename")
    # Strip any directory components and disallow control/unsafe characters.
    name = Path(raw_name.replace("\\", "/")).name.strip()
    name = _SAFE_FILENAME_RE.sub("_", name)
    if not name or name in (".", "..") or len(name) > 255:
        raise BadRequestError("Invalid filename")
    return name


def _validate_xlsx_archive(content: bytes, settings: Settings) -> None:
    """Guard against malformed XLSX files, zip-bombs, and zip-slip entries."""
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as zf:
            infos = zf.infolist()
            if len(infos) > settings.max_xlsx_entries:
                raise BadRequestError("XLSX archive exceeds maximum entry count")
            names = set()
            total_uncompressed = 0
            for info in infos:
                norm = info.filename.replace("\\", "/")
                if (
                    norm.startswith("/")
                    or ".." in norm.split("/")
                    or re.match(r"^[A-Za-z]:", norm)
                    or norm.casefold() in names
                    or stat.S_ISLNK(info.external_attr >> 16)
                    or info.flag_bits & 1
                ):
                    raise BadRequestError("XLSX archive contains unsafe entry path")
                total_uncompressed += info.file_size
                if total_uncompressed > settings.max_xlsx_uncompressed_bytes:
                    raise BadRequestError(
                        "XLSX archive exceeds maximum uncompressed size limit"
                    )
                names.add(norm.casefold())
            if not {"[content_types].xml", "_rels/.rels", "xl/workbook.xml"}.issubset(
                names
            ):
                raise BadRequestError("Invalid XLSX archive structure")
            if any(name.endswith("vbaproject.bin") for name in names):
                raise BadRequestError("Macro-enabled workbooks are unsupported")
            if zf.testzip() is not None:
                raise BadRequestError("Corrupted XLSX archive entry")
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError) as exc:
        raise BadRequestError("Corrupted or malformed XLSX archive") from exc


def _validate_and_read(
    upload: UploadFile, settings: Settings
) -> tuple[str, str, bytes]:
    filename = _safe_filename(upload.filename)
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_FORMATS:
        raise BadRequestError("Only .pdf and .xlsx files are accepted")
    fmt, magic = ALLOWED_FORMATS[ext]

    # Exact bounded streaming read: never buffer more than max_upload_bytes + 1 byte.
    chunks: list[bytes] = []
    total = 0
    chunk_size = 1024 * 1024
    while True:
        remaining = settings.max_upload_bytes - total
        chunk = upload.file.read(min(chunk_size, remaining + 1))
        if not chunk:
            break
        total += len(chunk)
        if total > settings.max_upload_bytes:
            raise PayloadTooLargeError(
                f"File exceeds maximum allowed size of {settings.max_upload_bytes} bytes"
            )
        chunks.append(chunk)
    content = b"".join(chunks)
    if not content:
        raise BadRequestError("Uploaded file is empty")
    if not content.startswith(magic):
        raise BadRequestError(
            f"File contents do not match expected {fmt.upper()} signature"
        )
    if fmt == "pdf" and not _PDF_HEADER_RE.match(content):
        raise BadRequestError("Malformed PDF version header")
    if fmt == "xlsx":
        _validate_xlsx_archive(content, settings)
    return filename, fmt, content


@router.post(
    "/companies/{company_id}/documents",
    response_model=DocumentUploadResponse,
    status_code=status.HTTP_201_CREATED,
)
def upload_document(
    company_id: UUID,
    file: UploadFile = File(...),
    fiscal_year_label: str | None = Form(default=None, max_length=32),
    settings: Settings = Depends(get_settings),
    user: User = Depends(require_roles("analyst", "admin")),
    db: Session = Depends(get_db),
) -> DocumentUploadResponse:
    if db.get(Company, company_id) is None:
        raise NotFoundError("Company not found")

    filename, fmt, content = _validate_and_read(file, settings)
    sha256 = hashlib.sha256(content).hexdigest()

    # Content-addressed path prevents overwrite & path traversal.
    upload_root = settings.upload_root.resolve()
    upload_root.mkdir(parents=True, exist_ok=True)
    target_path = upload_root / f"{sha256}.{fmt}"

    tmp_name: str | None = None
    wrote_final = False
    with serialize_mutation(db, f"bankrisk:document:{sha256}"):
        try:
            doc, created = register_document(
                db,
                company_id=company_id,
                sha256=sha256,
                filename=filename,
                fmt=fmt,
                storage_path=str(target_path),
                size_bytes=len(content),
                fiscal_year_label=fiscal_year_label,
                uploaded_by=user.id,
            )
            if doc.company_id != company_id:
                raise ConflictError(
                    "Identical document is already registered to another company"
                )
            if not created:
                try:
                    with Path(doc.storage_path).open("rb") as stream:
                        if hashlib.file_digest(stream, "sha256").hexdigest() != sha256:
                            raise ConflictError(
                                "Stored document integrity check failed"
                            )
                except OSError as exc:
                    raise ConflictError("Stored document is unavailable") from exc
            else:
                if target_path.exists():
                    with target_path.open("rb") as stream:
                        if hashlib.file_digest(stream, "sha256").hexdigest() != sha256:
                            raise ConflictError(
                                "Stored document integrity check failed"
                            )
                else:
                    fd, tmp_name = tempfile.mkstemp(
                        dir=upload_root, suffix=f".{fmt}.tmp"
                    )
                    with os.fdopen(fd, "wb") as stream:
                        stream.write(content)
                        stream.flush()
                        os.fsync(stream.fileno())
                    os.replace(tmp_name, target_path)
                    tmp_name = None
                    wrote_final = True
            db.commit()
        except Exception:
            db.rollback()
            if tmp_name:
                Path(tmp_name).unlink(missing_ok=True)
            if wrote_final:
                # Commit failure can be ambiguous. Reacquire lock and inspect
                # registration before touching the shared content-addressed path.
                try:
                    with serialize_mutation(db, f"bankrisk:document:{sha256}"):
                        if (
                            db.scalar(select(Document).where(Document.sha256 == sha256))
                            is None
                        ):
                            target_path.unlink(missing_ok=True)
                        db.rollback()
                except Exception:  # noqa: BLE001 - cleanup failure must not mask upload failure
                    db.rollback()
                    # Preserve an unverifiable file for safe deduplicated retry.
            raise

    db.refresh(doc)
    return DocumentUploadResponse(
        document=DocumentResponse.model_validate(doc),
        created=created,
        duplicate_detected=not created,
    )


@router.get("/documents", response_model=PageResponse[DocumentResponse])
def list_documents(
    company_id: UUID | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PageResponse[DocumentResponse]:
    stmt = select(Document)
    count_stmt = select(func.count(Document.id))
    if company_id is not None:
        stmt = stmt.where(Document.company_id == company_id)
        count_stmt = count_stmt.where(Document.company_id == company_id)
    total = db.scalar(count_stmt) or 0
    rows = db.scalars(
        stmt.order_by(Document.uploaded_at.desc()).limit(limit).offset(offset)
    ).all()
    return PageResponse(
        items=[DocumentResponse.model_validate(r) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/documents/{document_id}", response_model=DocumentResponse)
def get_document(
    document_id: UUID,
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Document:
    doc = db.get(Document, document_id)
    if doc is None:
        raise NotFoundError("Document not found")
    return doc
