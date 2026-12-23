"""Authentication, HTTP-only JWT cookie sessions and RBAC user management."""

import secrets
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response, status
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
    ConflictError,
    ForbiddenError,
    NotFoundError,
    TooManyRequestsError,
    UnauthorizedError,
)
from backend.app.core.security import (
    create_access_token,
    hash_password,
    verify_password,
)
from backend.app.db.models import AuditEvent, User
from backend.app.schemas.api import (
    LoginRequest,
    RegisterRequest,
    RoleUpdateRequest,
    UserResponse,
)

router = APIRouter(prefix="/auth", tags=["auth"])


def _set_session_cookie(
    response: Response, token: str, csrf_token: str, settings: Settings
) -> None:
    response.set_cookie(
        key=settings.cookie_name,
        value=token,
        max_age=settings.jwt_expire_minutes * 60,
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.cookie_samesite,
        path="/",
    )
    # Readable CSRF cookie paired with X-CSRF-Token header (double-submit pattern).
    response.set_cookie(
        key=settings.csrf_cookie_name,
        value=csrf_token,
        max_age=settings.jwt_expire_minutes * 60,
        httponly=False,
        secure=settings.cookie_secure,
        samesite=settings.cookie_samesite,
        path="/",
    )


@router.post(
    "/register", response_model=UserResponse, status_code=status.HTTP_201_CREATED
)
def register(
    body: RegisterRequest,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> User:
    if not settings.allow_open_registration:
        raise ForbiddenError("Open registration is disabled")
    password_hash = hash_password(body.password)
    with serialize_mutation(db, "bankrisk:users"):
        existing = db.scalar(select(User).where(User.email == body.email))
        if existing is not None:
            raise ConflictError("An account with this email already exists")

        # Production admin provisioning requires an out-of-band trusted action.
        user_count = db.scalar(select(func.count(User.id))) or 0
        if not user_count and settings.environment.strip().lower() == "production":
            raise ForbiddenError("An administrator must provision the first account")
        role = "admin" if user_count == 0 else "viewer"
        user = User(
            email=body.email,
            password_hash=password_hash,
            role=role,
            is_active=True,
        )
        db.add(user)
        db.flush()
        db.add(
            AuditEvent(
                actor_id=user.id,
                action="user_registered",
                entity_type="user",
                entity_id=str(user.id),
                after_json={"email": user.email, "role": user.role},
            )
        )
        db.commit()
    db.refresh(user)
    return user


@router.post("/login", response_model=UserResponse)
def login(
    request: Request,
    body: LoginRequest,
    response: Response,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> User:
    client_ip = request.client.host if request.client else "unknown"
    allowed, retry_after = request.app.state.login_limiter.check(
        f"ip:{client_ip}", f"email:{body.email}"
    )
    if not allowed:
        raise TooManyRequestsError(
            "Too many login attempts; please retry later",
            details={"retry_after_seconds": retry_after},
        )
    user = db.scalar(select(User).where(User.email == body.email))
    if (
        user is None
        or not user.is_active
        or not verify_password(body.password, user.password_hash)
    ):
        raise UnauthorizedError("Invalid email or password")

    csrf_token = secrets.token_urlsafe(24)
    token = create_access_token(
        user_id=user.id,
        role=user.role,
        secret_key=settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
        expire_minutes=settings.jwt_expire_minutes,
        csrf_token=csrf_token,
    )
    _set_session_cookie(response, token, csrf_token, settings)
    return user


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    request: Request,
    response: Response,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> None:
    """Clear session and CSRF cookies.

    Note: Stateless JWT tokens remain cryptographically valid until ``exp`` if copied
    before logout; server-side token revocation requires a future Redis/DB denylist.
    """
    if request.cookies.get(settings.cookie_name):
        try:
            get_current_user(request, settings, db)
        except UnauthorizedError:
            # Expired or revoked sessions can still be cleared.
            pass
    for cookie_key, httponly in (
        (settings.cookie_name, True),
        (settings.csrf_cookie_name, False),
    ):
        response.delete_cookie(
            key=cookie_key,
            httponly=httponly,
            secure=settings.cookie_secure,
            samesite=settings.cookie_samesite,
            path="/",
        )


@router.get("/me", response_model=UserResponse)
def me(current_user: User = Depends(get_current_user)) -> User:
    return current_user


@router.get("/users", response_model=list[UserResponse])
def list_users(
    _: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> list[User]:
    return list(db.scalars(select(User).order_by(User.created_at.asc())).all())


@router.patch("/users/{user_id}/role", response_model=UserResponse)
def update_user_role(
    user_id: UUID,
    body: RoleUpdateRequest,
    admin: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> User:
    with serialize_mutation(db, "bankrisk:users"):
        # Recheck the actor after acquiring the same lock used by all role changes.
        db.refresh(admin)
        if not admin.is_active or admin.role != "admin":
            raise ForbiddenError("Administrator role required")
        user = db.get(User, user_id, populate_existing=True)
        if user is None:
            raise NotFoundError("User not found")
        new_active = user.is_active if body.is_active is None else body.is_active
        if (
            user.role == "admin"
            and user.is_active
            and (body.role != "admin" or not new_active)
        ):
            active_admins = (
                db.scalar(
                    select(func.count(User.id)).where(
                        User.role == "admin", User.is_active.is_(True)
                    )
                )
                or 0
            )
            if active_admins <= 1:
                raise ConflictError("Cannot demote or deactivate the last active admin")
        before = {"role": user.role, "is_active": user.is_active}
        user.role = body.role
        if body.is_active is not None:
            user.is_active = body.is_active
        db.add(
            AuditEvent(
                actor_id=admin.id,
                action="user_role_updated",
                entity_type="user",
                entity_id=str(user.id),
                before_json=before,
                after_json={"role": user.role, "is_active": user.is_active},
            )
        )
        db.commit()
    db.refresh(user)
    return user
