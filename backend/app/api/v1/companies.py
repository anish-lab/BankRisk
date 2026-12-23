"""Company management APIs (unrestricted issuers beyond initial four)."""

from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.api.deps import get_current_user, get_db, require_roles
from backend.app.core.errors import ConflictError, NotFoundError
from backend.app.db.models import AuditEvent, Company, User
from backend.app.schemas.api import (
    CompanyCreate,
    CompanyResponse,
    CompanyUpdate,
    PageResponse,
)

router = APIRouter(prefix="/companies", tags=["companies"])


@router.get("", response_model=PageResponse[CompanyResponse])
def list_companies(
    q: str | None = Query(default=None, max_length=128),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PageResponse[CompanyResponse]:
    stmt = select(Company)
    count_stmt = select(func.count(Company.id))
    if q:
        pattern = f"%{q.strip()}%"
        stmt = stmt.where(Company.legal_name.ilike(pattern))
        count_stmt = count_stmt.where(Company.legal_name.ilike(pattern))
    total = db.scalar(count_stmt) or 0
    rows = db.scalars(
        stmt.order_by(Company.legal_name.asc()).limit(limit).offset(offset)
    ).all()
    return PageResponse(
        items=[CompanyResponse.model_validate(r) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post("", response_model=CompanyResponse, status_code=status.HTTP_201_CREATED)
def create_company(
    body: CompanyCreate,
    user: User = Depends(require_roles("analyst", "admin")),
    db: Session = Depends(get_db),
) -> Company:
    if db.scalar(select(Company).where(Company.legal_name == body.legal_name)):
        raise ConflictError("Company with this legal name already exists")
    if body.isin and db.scalar(select(Company).where(Company.isin == body.isin)):
        raise ConflictError("Company with this ISIN already exists")
    company = Company(**body.model_dump())
    try:
        db.add(company)
        db.flush()
        db.add(
            AuditEvent(
                actor_id=user.id,
                action="company_created",
                entity_type="company",
                entity_id=str(company.id),
                after_json={"legal_name": company.legal_name},
            )
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError(
            "Company with this legal name or ISIN already exists"
        ) from exc
    db.refresh(company)
    return company


@router.get("/{company_id}", response_model=CompanyResponse)
def get_company(
    company_id: UUID,
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Company:
    company = db.get(Company, company_id)
    if company is None:
        raise NotFoundError("Company not found")
    return company


@router.patch("/{company_id}", response_model=CompanyResponse)
def update_company(
    company_id: UUID,
    body: CompanyUpdate,
    user: User = Depends(require_roles("analyst", "admin")),
    db: Session = Depends(get_db),
) -> Company:
    company = db.get(Company, company_id)
    if company is None:
        raise NotFoundError("Company not found")
    updates = body.model_dump(exclude_unset=True)
    if (
        "isin" in updates
        and updates["isin"]
        and db.scalar(
            select(Company).where(
                Company.isin == updates["isin"], Company.id != company.id
            )
        )
    ):
        raise ConflictError("Another company already uses this ISIN")
    before = {k: getattr(company, k) for k in updates}
    for k, v in updates.items():
        setattr(company, k, v)
    db.add(
        AuditEvent(
            actor_id=user.id,
            action="company_updated",
            entity_type="company",
            entity_id=str(company.id),
            before_json=before,
            after_json=updates,
        )
    )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("Company update conflicts with an existing record") from exc
    db.refresh(company)
    return company
