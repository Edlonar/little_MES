"""User accounts: authentication, lockout, password management (EF-ADM-01, EF-ADM-05)."""

import uuid
from collections.abc import Sequence
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from openmes.audit import service as audit
from openmes.audit.service import AuditContext
from openmes.core.config import Settings
from openmes.core.db import utcnow
from openmes.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ServiceError
from openmes.core.security import hash_password, password_policy_errors, verify_password
from openmes.users.backends import backend_for
from openmes.users.models import Site, User
from openmes.users.permissions import Permission, Role

ENTITY = "user"

# Verified against when the username is unknown, so that timing does not reveal it.
_DUMMY_HASH = hash_password("dummy-password-for-timing")


def require(ctx: AuditContext, permission: Permission) -> User:
    if ctx.user is None or not ctx.user.can(permission):
        raise PermissionDeniedError()
    return ctx.user


def get_or_create_site(session: Session, code: str, name: str | None = None) -> Site:
    site = session.scalar(select(Site).where(Site.code == code))
    if site is None:
        site = Site(code=code, name=name or code)
        session.add(site)
        session.flush()
    return site


def _check_password(password: str, settings: Settings) -> None:
    errors = password_policy_errors(password, settings.password_min_length)
    if errors:
        raise ServiceError(errors[0], min_length=settings.password_min_length)


def authenticate(
    session: Session,
    username: str,
    password: str,
    settings: Settings,
    client_address: str | None = None,
) -> User:
    """Return the user, or raise. Every attempt is written to the audit trail."""
    user = session.scalar(select(User).where(User.username == username))
    now = utcnow()

    def fail(reason: str) -> ServiceError:
        ctx = AuditContext(
            user=user, site_id=user.site_id if user else None, client_address=client_address
        )
        audit.record(
            session,
            ctx,
            entity_type=ENTITY,
            entity_id=user.id if user else None,
            action="login_failed",
            reason=reason,
            username=username,
        )
        session.commit()
        return ServiceError("login.invalid")

    if user is None:
        verify_password(password, _DUMMY_HASH)
        raise fail("unknown_user")
    if not user.is_active:
        raise fail("inactive")
    if user.locked_until is not None and user.locked_until > now:
        raise fail("locked")
    backend = backend_for(user)
    if backend is None or not backend.verify(user, password):
        user.failed_login_count += 1
        if user.failed_login_count >= settings.max_failed_logins:
            user.locked_until = now + timedelta(minutes=settings.lockout_minutes)
            user.failed_login_count = 0
            audit.record(
                session,
                AuditContext(user=user, site_id=user.site_id, client_address=client_address),
                entity_type=ENTITY,
                entity_id=user.id,
                action="locked",
                after={"locked_until": user.locked_until},
            )
        raise fail("bad_password")

    user.failed_login_count = 0
    user.locked_until = None
    audit.record(
        session,
        AuditContext.for_user(user, client_address),
        entity_type=ENTITY,
        entity_id=user.id,
        action="login",
    )
    return user


def list_users(session: Session, ctx: AuditContext) -> Sequence[User]:
    require(ctx, Permission.MANAGE_USERS)
    return session.scalars(
        select(User).where(User.site_id == ctx.site_id).order_by(User.username)
    ).all()


def get_user(session: Session, user_id: uuid.UUID) -> User:
    user = session.get(User, user_id)
    if user is None:
        raise NotFoundError("error.not_found")
    return user


def create_user(
    session: Session,
    ctx: AuditContext,
    settings: Settings,
    *,
    username: str,
    password: str,
    role: Role,
    full_name: str = "",
    preferred_language: str | None = None,
    site: Site | None = None,
) -> User:
    """Create a local account. ``ctx.user`` may be None only for the bootstrap admin."""
    if ctx.user is not None:
        require(ctx, Permission.MANAGE_USERS)
    username = username.strip()
    if not username:
        raise ServiceError("user.username_required")
    if session.scalar(select(User.id).where(User.username == username)):
        raise ConflictError("user.username_taken", username=username)
    _check_password(password, settings)
    site_id = site.id if site else ctx.site_id
    if site_id is None:
        raise ServiceError("error.site_required")
    user = User(
        site_id=site_id,
        username=username,
        full_name=full_name.strip(),
        password_hash=hash_password(password),
        role=Role(role).value,
        preferred_language=preferred_language or None,
        must_change_password=ctx.user is not None,
    )
    session.add(user)
    session.flush()
    audit.record(
        session,
        ctx,
        entity_type=ENTITY,
        entity_id=user.id,
        action="create",
        after=user.audit_snapshot(),
        username=None if ctx.user else "system",
    )
    return user


def update_user(
    session: Session,
    ctx: AuditContext,
    user: User,
    *,
    full_name: str | None = None,
    role: Role | None = None,
    is_active: bool | None = None,
) -> User:
    actor = require(ctx, Permission.MANAGE_USERS)
    if user.id == actor.id and (is_active is False or (role and role != Role.ADMIN)):
        raise ServiceError("user.cannot_demote_self")
    before = user.audit_snapshot()
    if full_name is not None:
        user.full_name = full_name.strip()
    if role is not None:
        user.role = Role(role).value
    if is_active is not None:
        user.is_active = is_active
        if is_active:
            user.locked_until = None
            user.failed_login_count = 0
    old, new = audit.changed_fields(before, user.audit_snapshot())
    if new:
        audit.record(
            session,
            ctx,
            entity_type=ENTITY,
            entity_id=user.id,
            action="update",
            before=old,
            after=new,
        )
    return user


def reset_password(
    session: Session, ctx: AuditContext, settings: Settings, user: User, new_password: str
) -> None:
    """Admin reset: the user must choose a new password at next login."""
    require(ctx, Permission.MANAGE_USERS)
    _check_password(new_password, settings)
    user.password_hash = hash_password(new_password)
    user.must_change_password = True
    user.locked_until = None
    user.failed_login_count = 0
    audit.record(session, ctx, entity_type=ENTITY, entity_id=user.id, action="password_reset")


def change_own_password(
    session: Session,
    ctx: AuditContext,
    settings: Settings,
    current_password: str,
    new_password: str,
) -> None:
    user = ctx.user
    if user is None:
        raise PermissionDeniedError()
    if not verify_password(current_password, user.password_hash):
        raise ServiceError("password.current_invalid")
    if current_password == new_password:
        raise ServiceError("password.must_differ")
    _check_password(new_password, settings)
    user.password_hash = hash_password(new_password)
    user.must_change_password = False
    audit.record(session, ctx, entity_type=ENTITY, entity_id=user.id, action="password_change")


def set_preferred_language(session: Session, ctx: AuditContext, language: str | None) -> None:
    user = ctx.user
    if user is None:
        raise PermissionDeniedError()
    before = user.audit_snapshot()
    user.preferred_language = language or None
    old, new = audit.changed_fields(before, user.audit_snapshot())
    if new:
        audit.record(
            session,
            ctx,
            entity_type=ENTITY,
            entity_id=user.id,
            action="update",
            before=old,
            after=new,
        )
