from datetime import timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from openmes.audit.models import AuditEntry
from openmes.audit.service import AuditContext
from openmes.core.config import Settings
from openmes.core.db import utcnow
from openmes.core.errors import ConflictError, PermissionDeniedError, ServiceError
from openmes.core.security import verify_password
from openmes.users import service
from openmes.users.models import User
from openmes.users.permissions import Role
from tests.conftest import PASSWORD


def actions(db: Session, username: str) -> list[str]:
    return list(
        db.scalars(
            select(AuditEntry.action)
            .where(AuditEntry.username == username)
            .order_by(AuditEntry.occurred_at)
        )
    )


def test_password_is_hashed_with_argon2(admin: User) -> None:
    assert admin.password_hash.startswith("$argon2id$")
    assert verify_password(PASSWORD, admin.password_hash)


def test_successful_login_is_audited(db: Session, settings: Settings, operator: User) -> None:
    user = service.authenticate(db, "operator", PASSWORD, settings, "10.0.0.5")
    db.commit()
    assert user.id == operator.id
    entry = db.scalars(select(AuditEntry).where(AuditEntry.action == "login")).one()
    assert entry.client_address == "10.0.0.5"


def test_unknown_user_failure_is_audited(db: Session, settings: Settings, site: object) -> None:
    with pytest.raises(ServiceError):
        service.authenticate(db, "ghost", "whatever", settings)
    entry = db.scalars(select(AuditEntry).where(AuditEntry.action == "login_failed")).one()
    assert entry.username == "ghost"
    assert entry.reason == "unknown_user"


def test_account_locks_after_repeated_failures(
    db: Session, settings: Settings, operator: User
) -> None:
    for _ in range(settings.max_failed_logins):
        with pytest.raises(ServiceError):
            service.authenticate(db, "operator", "wrong-password", settings)
    db.refresh(operator)
    assert operator.locked_until is not None
    # Even the right password is refused while locked.
    with pytest.raises(ServiceError):
        service.authenticate(db, "operator", PASSWORD, settings)
    assert "locked" in actions(db, "operator")
    # Once the lock expires, the right password works again.
    operator.locked_until = utcnow() - timedelta(seconds=1)
    db.commit()
    assert service.authenticate(db, "operator", PASSWORD, settings).id == operator.id


def test_inactive_user_cannot_log_in(
    db: Session, settings: Settings, admin: User, operator: User
) -> None:
    service.update_user(db, AuditContext.for_user(admin), operator, is_active=False)
    db.commit()
    with pytest.raises(ServiceError):
        service.authenticate(db, "operator", PASSWORD, settings)


def test_password_policy(db: Session, settings: Settings, admin: User) -> None:
    ctx = AuditContext.for_user(admin)
    with pytest.raises(ServiceError) as exc:
        service.create_user(db, ctx, settings, username="u1", password="short1", role=Role.OPERATOR)
    assert exc.value.key == "password.too_short"
    with pytest.raises(ServiceError) as exc:
        service.create_user(
            db, ctx, settings, username="u1", password="onlyletters", role=Role.OPERATOR
        )
    assert exc.value.key == "password.needs_mix"


def test_admin_creates_user_who_must_change_password(
    db: Session, settings: Settings, admin: User
) -> None:
    user = service.create_user(
        db,
        AuditContext.for_user(admin),
        settings,
        username="newbie",
        password="Welcome-123",
        role=Role.TEAM_LEAD,
    )
    db.commit()
    assert user.must_change_password
    assert user.site_id == admin.site_id
    entry = db.scalars(select(AuditEntry).where(AuditEntry.entity_id == str(user.id))).one()
    assert entry.action == "create"
    assert entry.username == "admin"
    assert entry.after is not None and entry.after["role"] == "team_lead"
    assert "password_hash" not in entry.after


def test_duplicate_username_is_rejected(db: Session, settings: Settings, admin: User) -> None:
    with pytest.raises(ConflictError):
        service.create_user(
            db,
            AuditContext.for_user(admin),
            settings,
            username="admin",
            password=PASSWORD,
            role=Role.ADMIN,
        )


def test_only_admin_manages_users(db: Session, settings: Settings, lead: User) -> None:
    with pytest.raises(PermissionDeniedError):
        service.create_user(
            db,
            AuditContext.for_user(lead),
            settings,
            username="x",
            password=PASSWORD,
            role=Role.OPERATOR,
        )
    with pytest.raises(PermissionDeniedError):
        service.list_users(db, AuditContext.for_user(lead))


def test_admin_cannot_demote_self(db: Session, admin: User) -> None:
    with pytest.raises(ServiceError):
        service.update_user(db, AuditContext.for_user(admin), admin, role=Role.OPERATOR)
    with pytest.raises(ServiceError):
        service.update_user(db, AuditContext.for_user(admin), admin, is_active=False)


def test_update_audits_only_changed_fields(db: Session, admin: User, operator: User) -> None:
    service.update_user(
        db, AuditContext.for_user(admin), operator, full_name="Op One", role=Role.OPERATOR
    )
    db.commit()
    entry = db.scalars(
        select(AuditEntry).where(
            AuditEntry.entity_id == str(operator.id), AuditEntry.action == "update"
        )
    ).one()
    assert entry.before == {"full_name": ""}
    assert entry.after == {"full_name": "Op One"}


def test_password_reset_and_change(
    db: Session, settings: Settings, admin: User, operator: User
) -> None:
    service.reset_password(db, AuditContext.for_user(admin), settings, operator, "Temporary-1")
    db.commit()
    assert operator.must_change_password
    ctx = AuditContext.for_user(operator)
    with pytest.raises(ServiceError):
        service.change_own_password(db, ctx, settings, "bad-current", "Brand-new-2")
    with pytest.raises(ServiceError):
        service.change_own_password(db, ctx, settings, "Temporary-1", "Temporary-1")
    service.change_own_password(db, ctx, settings, "Temporary-1", "Brand-new-2")
    db.commit()
    assert not operator.must_change_password
    assert verify_password("Brand-new-2", operator.password_hash)
    assert {"password_reset", "password_change"} <= set(
        db.scalars(select(AuditEntry.action).where(AuditEntry.entity_id == str(operator.id)))
    )
