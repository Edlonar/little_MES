"""US-ADM-04: downtime and scrap reason trees."""

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from openmes.audit.models import AuditEntry
from openmes.audit.service import AuditContext
from openmes.core.errors import ConflictError, PermissionDeniedError, ServiceError
from openmes.reasons import service
from openmes.reasons.models import ReasonKind
from openmes.reasons.schemas import CategoryCreate, CategoryData, ReasonData
from openmes.users.models import User
from tests.test_plant import build_line


def test_tree_with_planned_category_and_stations(db: Session, admin: User) -> None:
    _line, units = build_line(db, admin)
    ctx = AuditContext.for_user(admin)
    breakdown = service.create_category(
        db, ctx, CategoryCreate(kind=ReasonKind.DOWNTIME, code="BRK", name="Breakdown")
    )
    pause = service.create_category(
        db, ctx, CategoryCreate(kind=ReasonKind.DOWNTIME, code="PB", name="Break", planned=True)
    )
    spindle = service.create_reason(
        db,
        ctx,
        ReasonData(
            category_id=breakdown.id, code="BRK-SP", name="Spindle", work_unit_ids=[units[1].id]
        ),
    )
    meal = service.create_reason(
        db, ctx, ReasonData(category_id=pause.id, code="PB-M", name="Meal")
    )
    db.commit()
    assert meal.planned and not spindle.planned
    on_first = service.reasons_for_work_unit(db, ctx, ReasonKind.DOWNTIME, units[0].id)
    on_second = service.reasons_for_work_unit(db, ctx, ReasonKind.DOWNTIME, units[1].id)
    assert [r.code for r in on_first] == ["PB-M"]
    assert [r.code for r in on_second] == ["BRK-SP", "PB-M"]
    # Scrap categories are never "planned".
    scrap = service.create_category(
        db, ctx, CategoryCreate(kind=ReasonKind.SCRAP, code="DIM", name="Dim", planned=True)
    )
    assert scrap.planned is False


def test_reasons_are_archived_not_deleted(db: Session, admin: User) -> None:
    ctx = AuditContext.for_user(admin)
    cat = service.create_category(
        db, ctx, CategoryCreate(kind=ReasonKind.SCRAP, code="ASP", name="Aspect")
    )
    reason = service.create_reason(db, ctx, ReasonData(category_id=cat.id, code="S1", name="Scr"))
    with pytest.raises(ConflictError):
        service.set_category_archived(db, ctx, cat.id, True)
    service.set_reason_archived(db, ctx, reason.id, True)
    service.set_category_archived(db, ctx, cat.id, True)
    with pytest.raises(ConflictError):
        service.set_reason_archived(db, ctx, reason.id, False)
    db.commit()
    assert service.list_tree(db, ctx, ReasonKind.SCRAP, include_archived=False) == []
    assert service.list_tree(db, ctx, ReasonKind.SCRAP)[0].reasons[0].is_archived
    actions = db.scalars(select(AuditEntry.action).where(AuditEntry.entity_type == "reason"))
    assert "archive" in set(actions)


def test_reorder_and_move(db: Session, admin: User) -> None:
    ctx = AuditContext.for_user(admin)
    a = service.create_category(
        db, ctx, CategoryCreate(kind=ReasonKind.DOWNTIME, code="A", name="A")
    )
    b = service.create_category(
        db, ctx, CategoryCreate(kind=ReasonKind.DOWNTIME, code="B", name="B")
    )
    r1 = service.create_reason(db, ctx, ReasonData(category_id=a.id, code="R1", name="1"))
    service.create_reason(db, ctx, ReasonData(category_id=a.id, code="R2", name="2"))
    service.move_reason(db, ctx, r1.id, 1)
    service.move_category(db, ctx, b.id, -1)
    db.commit()
    tree = service.list_tree(db, ctx, ReasonKind.DOWNTIME)
    assert [c.code for c in tree] == ["B", "A"]
    assert [r.code for r in tree[1].reasons] == ["R2", "R1"]
    service.update_reason(db, ctx, r1.id, ReasonData(category_id=b.id, code="R1", name="One"))
    service.update_category(db, ctx, b.id, CategoryData(code="B", name="Bee", planned=True))
    db.commit()
    assert r1.category_id == b.id and r1.planned
    scrap = service.create_category(
        db, ctx, CategoryCreate(kind=ReasonKind.SCRAP, code="S", name="S")
    )
    with pytest.raises(ServiceError):
        service.update_reason(db, ctx, r1.id, ReasonData(category_id=scrap.id, code="R1", name="x"))
    with pytest.raises(ConflictError):
        service.create_reason(db, ctx, ReasonData(category_id=a.id, code="R2", name="dup"))


def test_default_set_in_site_language_and_idempotent(db: Session, admin: User) -> None:
    ctx = AuditContext.for_user(admin)
    created = service.load_defaults(db, ctx, "fr")
    db.commit()
    assert created > 10
    assert service.load_defaults(db, ctx, "fr") == 0
    tree = service.list_tree(db, ctx, ReasonKind.DOWNTIME)
    names = {c.code: c for c in tree}
    assert names["BRK"].name == "Panne" and not names["BRK"].planned
    assert names["PBRK"].planned
    assert service.list_tree(db, ctx, ReasonKind.SCRAP)


def test_lead_cannot_change_reasons(db: Session, lead: User) -> None:
    with pytest.raises(PermissionDeniedError):
        service.create_category(
            db,
            AuditContext.for_user(lead),
            CategoryCreate(kind=ReasonKind.DOWNTIME, code="A", name="A"),
        )
