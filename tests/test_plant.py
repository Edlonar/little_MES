"""US-ADM-02: describe the plant (site > area > line > station > equipment) and its shifts."""

from datetime import time

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from openmes.audit.models import AuditEntry
from openmes.audit.service import AuditContext
from openmes.core.errors import ConflictError, PermissionDeniedError, ServiceError
from openmes.plant import service
from openmes.plant.models import ExecutionModel, Level, WorkCenter, WorkUnit
from openmes.plant.schemas import NodeCreate, NodeUpdate, ShiftData, SiteUpdate
from openmes.users.models import User


def build_line(db: Session, admin: User) -> tuple[WorkCenter, list[WorkUnit]]:
    ctx = AuditContext.for_user(admin)
    area = service.create_node(db, ctx, NodeCreate(level=Level.AREA, code="A1", name="Shop"))
    line = service.create_node(
        db, ctx, NodeCreate(level=Level.WORK_CENTER, parent_id=area.id, code="L1", name="Line 1")
    )
    units = [
        service.create_node(
            db,
            ctx,
            NodeCreate(level=Level.WORK_UNIT, parent_id=line.id, code=f"P-{i}0", name=f"St {i}"),
        )
        for i in (1, 2)
    ]
    db.commit()
    assert isinstance(line, WorkCenter)
    return line, [u for u in units if isinstance(u, WorkUnit)]


def test_hierarchy_is_built_and_audited(db: Session, admin: User) -> None:
    _line, units = build_line(db, admin)
    ctx = AuditContext.for_user(admin)
    service.create_node(
        db,
        ctx,
        NodeCreate(
            level=Level.EQUIPMENT,
            parent_id=units[0].id,
            code="CN1",
            name="CNC",
            equipment_class="cnc",
        ),
    )
    db.commit()
    tree = service.get_tree(db, ctx)
    assert [a.code for a in tree] == ["A1"]
    assert tree[0].work_centers[0].execution_model == ExecutionModel.DISCRETE
    assert [u.code for u in tree[0].work_centers[0].work_units] == ["P-10", "P-20"]
    assert tree[0].work_centers[0].work_units[0].equipment[0].equipment_class == "cnc"
    created = db.scalars(select(AuditEntry.entity_type).where(AuditEntry.action == "create")).all()
    assert {"area", "work_center", "work_unit", "equipment"} <= set(created)


def test_code_is_unique_within_its_parent_only(db: Session, admin: User) -> None:
    line, _units = build_line(db, admin)
    ctx = AuditContext.for_user(admin)
    with pytest.raises(ConflictError):
        service.create_node(
            db, ctx, NodeCreate(level=Level.WORK_UNIT, parent_id=line.id, code="P-10", name="x")
        )
    other = service.create_node(
        db, ctx, NodeCreate(level=Level.WORK_CENTER, parent_id=line.area_id, code="L2", name="L2")
    )
    # Same station code on another line is fine.
    service.create_node(
        db, ctx, NodeCreate(level=Level.WORK_UNIT, parent_id=other.id, code="P-10", name="x")
    )


def test_only_discrete_lines_in_mvp(db: Session, admin: User) -> None:
    line, _ = build_line(db, admin)
    with pytest.raises(ServiceError) as exc:
        service.update_node(
            db,
            AuditContext.for_user(admin),
            Level.WORK_CENTER,
            line.id,
            NodeUpdate(code="L1", name="Line 1", execution_model=ExecutionModel.BATCH),
        )
    assert exc.value.key == "plant.execution_model_unavailable"


def test_archive_rules(db: Session, admin: User) -> None:
    line, units = build_line(db, admin)
    ctx = AuditContext.for_user(admin)
    with pytest.raises(ConflictError) as exc:
        service.set_archived(db, ctx, Level.WORK_CENTER, line.id, True)
    assert exc.value.key == "plant.has_active_children"
    for unit in units:
        service.set_archived(db, ctx, Level.WORK_UNIT, unit.id, True)
    service.set_archived(db, ctx, Level.WORK_CENTER, line.id, True)
    with pytest.raises(ConflictError):
        service.set_archived(db, ctx, Level.WORK_UNIT, units[0].id, False)
    with pytest.raises(ConflictError):
        service.create_node(
            db, ctx, NodeCreate(level=Level.WORK_UNIT, parent_id=line.id, code="P-90", name="x")
        )
    service.set_archived(db, ctx, Level.WORK_CENTER, line.id, False)
    service.set_archived(db, ctx, Level.WORK_UNIT, units[0].id, False)
    db.commit()
    assert [u.code for u in service.list_work_units(db, ctx, usable_only=True)] == ["P-10"]
    actions = db.scalars(select(AuditEntry.action).where(AuditEntry.entity_type == "work_unit"))
    assert {"archive", "restore"} <= set(actions)


def test_site_timezone_and_language(db: Session, admin: User) -> None:
    ctx = AuditContext.for_user(admin)
    site = service.update_site(
        db, ctx, SiteUpdate(name="Lyon plant", timezone="Europe/Paris", default_language="fr")
    )
    assert (site.timezone, site.default_language) == ("Europe/Paris", "fr")
    with pytest.raises(ServiceError):
        service.update_site(
            db, ctx, SiteUpdate(name="x", timezone="Mars/Olympus", default_language="fr")
        )


def test_shift_calendar_gives_opening_time(db: Session, admin: User) -> None:
    ctx = AuditContext.for_user(admin)
    day = service.create_shift(
        db,
        ctx,
        ShiftData(
            code="AM", name="Morning", start_time=time(5), end_time=time(13), break_minutes=30
        ),
    )
    night = service.create_shift(
        db,
        ctx,
        ShiftData(code="N", name="Night", start_time=time(21), end_time=time(5), weekdays="71234"),
    )
    assert day.opening_minutes == 450 and day.weekly_opening_minutes == 450 * 5
    assert night.duration_minutes == 480 and night.weekdays == "12347"
    with pytest.raises(ServiceError):
        service.create_shift(
            db,
            ctx,
            ShiftData(code="X", name="x", start_time=time(8), end_time=time(9), break_minutes=60),
        )
    with pytest.raises(ConflictError):
        service.create_shift(
            db, ctx, ShiftData(code="AM", name="dup", start_time=time(1), end_time=time(2))
        )


def test_only_admin_changes_master_data(db: Session, admin: User, lead: User) -> None:
    lead_ctx = AuditContext.for_user(lead)
    with pytest.raises(PermissionDeniedError):
        service.create_node(db, lead_ctx, NodeCreate(level=Level.AREA, code="A9", name="x"))
    build_line(db, admin)
    assert service.get_tree(db, lead_ctx)  # reading is allowed
