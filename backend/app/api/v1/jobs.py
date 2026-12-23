"""Persistent DB-backed background processing job APIs."""

from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.api.deps import (
    get_current_user,
    get_db,
    require_roles,
    serialize_mutation,
)
from backend.app.core.errors import ConflictError, NotFoundError
from backend.app.db.models import AuditEvent, Document, ProcessingJob, User
from backend.app.schemas.api import JobCreate, JobResponse, JobStatus, PageResponse

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.post("", response_model=JobResponse, status_code=status.HTTP_201_CREATED)
def create_job(
    body: JobCreate,
    user: User = Depends(require_roles("analyst", "admin")),
    db: Session = Depends(get_db),
) -> ProcessingJob:
    """Register a persistent ``pending`` processing job in PostgreSQL.

    Note: Phase 3H-2 persists job records only; background worker execution of
    extraction and Stage 3A–3G pipelines is planned for Phases 3H-3/3H-4.
    """
    if body.document_id is not None and db.get(Document, body.document_id) is None:
        raise NotFoundError("Referenced document not found")
    job = ProcessingJob(
        document_id=body.document_id,
        job_type=body.job_type,
        status="pending",
        progress=0,
        payload_json=body.payload_json,
        created_by=user.id,
    )
    db.add(job)
    db.flush()
    db.add(
        AuditEvent(
            actor_id=user.id,
            action="job_created",
            entity_type="processing_job",
            entity_id=str(job.id),
            after_json={"job_type": job.job_type, "status": job.status},
        )
    )
    db.commit()
    db.refresh(job)
    return job


@router.get("", response_model=PageResponse[JobResponse])
def list_jobs(
    status_filter: JobStatus | None = Query(default=None, alias="status"),
    document_id: UUID | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PageResponse[JobResponse]:
    stmt = select(ProcessingJob)
    count_stmt = select(func.count(ProcessingJob.id))
    if status_filter is not None:
        stmt = stmt.where(ProcessingJob.status == status_filter)
        count_stmt = count_stmt.where(ProcessingJob.status == status_filter)
    if document_id is not None:
        stmt = stmt.where(ProcessingJob.document_id == document_id)
        count_stmt = count_stmt.where(ProcessingJob.document_id == document_id)
    total = db.scalar(count_stmt) or 0
    rows = db.scalars(
        stmt.order_by(ProcessingJob.created_at.desc()).limit(limit).offset(offset)
    ).all()
    return PageResponse(
        items=[JobResponse.model_validate(r) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{job_id}", response_model=JobResponse)
def get_job(
    job_id: UUID,
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ProcessingJob:
    job = db.get(ProcessingJob, job_id)
    if job is None:
        raise NotFoundError("Processing job not found")
    return job


@router.post("/{job_id}/cancel", response_model=JobResponse)
def cancel_job(
    job_id: UUID,
    user: User = Depends(require_roles("analyst", "admin")),
    db: Session = Depends(get_db),
) -> ProcessingJob:
    with serialize_mutation(db, f"bankrisk:job:{job_id}"):
        job = db.scalar(
            select(ProcessingJob).where(ProcessingJob.id == job_id).with_for_update()
        )
        if job is None:
            raise NotFoundError("Processing job not found")
        if job.status not in ("pending", "running"):
            raise ConflictError(f"Cannot cancel job in status '{job.status}'")
        before = {"status": job.status}
        job.status = "cancelled"
        job.finished_at = datetime.now(UTC)
        db.add(
            AuditEvent(
                actor_id=user.id,
                action="job_cancelled",
                entity_type="processing_job",
                entity_id=str(job.id),
                before_json=before,
                after_json={"status": "cancelled"},
            )
        )
        db.commit()
    db.refresh(job)
    return job
