import csv
import io
from datetime import timedelta

import pytest
from sqlalchemy import delete, select, update
from sqlalchemy.exc import DatabaseError
from sqlalchemy.orm import Session

from openmes.audit import service as audit
from openmes.audit.models import AuditEntry
from openmes.audit.service import AuditContext, AuditFilter, AuditTamperingError
from openmes.core.db import utcnow
from openmes.users.models import User


def _entry(db: Session, user: User, **kwargs: object) -> AuditEntry:
    params: dict[str, object] = {"entity_type": "material", "entity_id": "M1", "action": "create"}
    params.update(kwargs)
    entry = audit.record(db, AuditContext.for_user(user), **params)  # type: ignore[arg-type]
    db.commit()
    return entry


def test_record_stores_who_what_when(db: Session, admin: User) -> None:
    entry = _entry(db, admin, before={"name": "Old"}, after={"name": "New"}, reason="typo")
    assert entry.user_id == admin.id
    assert entry.username == "admin"
    assert entry.site_id == admin.site_id
    assert entry.occurred_at.tzinfo is not None
    assert abs(utcnow() - entry.occurred_at) < timedelta(minutes=1)
    assert entry.before == {"name": "Old"} and entry.after == {"name": "New"}


def test_orm_refuses_update_and_delete(db: Session, admin: User) -> None:
    entry = _entry(db, admin)
    entry.action = "tampered"
    with pytest.raises(AuditTamperingError):
        db.flush()
    db.rollback()
    db.delete(db.get(AuditEntry, entry.id))
    with pytest.raises(AuditTamperingError):
        db.flush()
    db.rollback()


def test_database_refuses_update_and_delete(db: Session, admin: User) -> None:
    """Bulk statements bypass the ORM guard: the database trigger must stop them."""
    entry = _entry(db, admin)
    table = AuditEntry.__table__
    for statement in (
        update(table).where(table.c.id == entry.id).values(action="tampered"),
        delete(table).where(table.c.id == entry.id),
    ):
        with pytest.raises(DatabaseError):
            db.execute(statement)
        db.rollback()
    assert db.scalars(select(AuditEntry.action).where(AuditEntry.id == entry.id)).one() == "create"


def test_search_filters(db: Session, admin: User, lead: User) -> None:
    _entry(db, admin, entity_type="material", entity_id="M1")
    _entry(db, lead, entity_type="work_order", entity_id="W1", action="status_change")
    assert {e.entity_id for e in audit.search(db, AuditFilter(username="lead"))} == {"W1"}
    assert {e.username for e in audit.search(db, AuditFilter(entity_type="material"))} >= {"admin"}
    future = utcnow() + timedelta(days=1)
    assert audit.search(db, AuditFilter(start=future)) == []


def test_csv_export(db: Session, admin: User) -> None:
    _entry(db, admin, after={"name": "Écrou"}, reason="note, with comma")
    rows = list(csv.reader(io.StringIO(audit.to_csv(audit.search(db, AuditFilter())))))
    assert rows[0] == list(audit.CSV_COLUMNS)
    data = next(r for r in rows[1:] if r[2] == "material")
    assert data[1] == "admin"
    assert "Écrou" in data[6]
    assert data[7] == "note, with comma"
