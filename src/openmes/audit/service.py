"""Write and query the audit trail.

Entries are added to the caller's session, so they are committed in the same
transaction as the change they describe: no change without its audit entry.
"""

import csv
import io
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import event, select
from sqlalchemy.orm import Session

from openmes.audit.models import AuditEntry
from openmes.users.models import User


class AuditTamperingError(RuntimeError):
    """Raised when code tries to modify or delete an audit entry."""


@event.listens_for(Session, "before_flush")
def _protect_audit_entries(session: Session, _ctx: object, _instances: object) -> None:
    for obj in list(session.dirty) + list(session.deleted):
        if isinstance(obj, AuditEntry):
            raise AuditTamperingError("audit entries are append-only")


@dataclass(frozen=True)
class AuditContext:
    """Who is acting, and from where."""

    user: User | None
    site_id: uuid.UUID | None
    client_address: str | None = None

    @classmethod
    def for_user(cls, user: User, client_address: str | None = None) -> "AuditContext":
        return cls(user=user, site_id=user.site_id, client_address=client_address)


def _jsonable(data: dict[str, Any] | None) -> dict[str, Any] | None:
    if data is None:
        return None
    out: dict[str, Any] = {}
    for key, value in data.items():
        if isinstance(value, datetime):
            out[key] = value.isoformat()
        elif isinstance(value, uuid.UUID):
            out[key] = str(value)
        elif value is None or isinstance(value, str | int | float | bool | list | dict):
            out[key] = value
        else:
            out[key] = str(value)
    return out


def changed_fields(
    before: dict[str, Any], after: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Keep only the keys whose value changed."""
    keys = [k for k in after if before.get(k) != after.get(k)]
    return {k: before.get(k) for k in keys}, {k: after[k] for k in keys}


def record(
    session: Session,
    ctx: AuditContext,
    *,
    entity_type: str,
    entity_id: object | None,
    action: str,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    reason: str | None = None,
    username: str | None = None,
) -> AuditEntry:
    entry = AuditEntry(
        site_id=ctx.site_id,
        user_id=ctx.user.id if ctx.user else None,
        username=username or (ctx.user.username if ctx.user else None),
        entity_type=entity_type,
        entity_id=str(entity_id) if entity_id is not None else None,
        action=action,
        before=_jsonable(before),
        after=_jsonable(after),
        reason=reason,
        client_address=ctx.client_address,
    )
    session.add(entry)
    return entry


@dataclass
class AuditFilter:
    username: str | None = None
    entity_type: str | None = None
    entity_id: str | None = None
    start: datetime | None = None
    end: datetime | None = None


def search(session: Session, flt: AuditFilter, limit: int | None = 200) -> Sequence[AuditEntry]:
    stmt = select(AuditEntry).order_by(AuditEntry.occurred_at.desc(), AuditEntry.id)
    if flt.username:
        stmt = stmt.where(AuditEntry.username == flt.username)
    if flt.entity_type:
        stmt = stmt.where(AuditEntry.entity_type == flt.entity_type)
    if flt.entity_id:
        stmt = stmt.where(AuditEntry.entity_id == flt.entity_id)
    if flt.start:
        stmt = stmt.where(AuditEntry.occurred_at >= flt.start)
    if flt.end:
        stmt = stmt.where(AuditEntry.occurred_at < flt.end)
    if limit is not None:
        stmt = stmt.limit(limit)
    return session.scalars(stmt).all()


CSV_COLUMNS = (
    "occurred_at",
    "username",
    "entity_type",
    "entity_id",
    "action",
    "before",
    "after",
    "reason",
    "client_address",
)


def to_csv(entries: Iterable[AuditEntry]) -> str:
    import json

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(CSV_COLUMNS)
    for e in entries:
        writer.writerow(
            [
                e.occurred_at.isoformat(),
                e.username or "",
                e.entity_type,
                e.entity_id or "",
                e.action,
                json.dumps(e.before, ensure_ascii=False) if e.before is not None else "",
                json.dumps(e.after, ensure_ascii=False) if e.after is not None else "",
                e.reason or "",
                e.client_address or "",
            ]
        )
    return buf.getvalue()
