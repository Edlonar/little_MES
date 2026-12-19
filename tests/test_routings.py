"""US-ADM-03: materials, BOMs and versioned routings."""

from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from openmes.audit.models import AuditEntry
from openmes.audit.service import AuditContext
from openmes.core.errors import ConflictError, ServiceError
from openmes.materials import service
from openmes.materials.models import MaterialDefinition, RoutingStatus, TrackingRule
from openmes.materials.schemas import (
    BomLineData,
    MaterialCreate,
    MaterialUpdate,
    OperationData,
    Parameter,
    parse_parameters,
)
from openmes.plant import service as plant
from openmes.plant.models import Level, WorkUnit
from openmes.users.models import User
from tests.test_plant import build_line


@pytest.fixture
def units(db: Session, admin: User) -> list[WorkUnit]:
    return build_line(db, admin)[1]


def _material(db: Session, admin: User, code: str, **kw: object) -> MaterialDefinition:
    m = service.create_material(
        db,
        AuditContext.for_user(admin),
        MaterialCreate(code=code, name=code, **kw),  # type: ignore[arg-type]
    )
    db.commit()
    return m


def _op(seq: int, unit: WorkUnit, minutes: str = "0.5") -> OperationData:
    return OperationData(
        sequence=seq, name=f"Op {seq}", work_unit_id=unit.id, standard_time=Decimal(minutes)
    )


def test_material_carries_unit_and_tracking_rule(db: Session, admin: User) -> None:
    ctx = AuditContext.for_user(admin)
    m = _material(db, admin, "A12", tracking=TrackingRule.LOT, unit="pcs")
    service.update_material(
        db,
        ctx,
        m,
        MaterialUpdate(name="Housing", unit="kg", material_type="finished", tracking="serial"),  # type: ignore[arg-type]
    )
    service.set_material_active(db, ctx, m, False)
    db.commit()
    assert (m.unit, m.tracking, m.is_active) == ("kg", "serial", False)
    entry = db.scalars(
        select(AuditEntry).where(AuditEntry.entity_id == str(m.id), AuditEntry.action == "update")
    ).one()
    assert entry.before == {"name": "A12", "unit": "pcs", "tracking": "lot"}


def test_routing_lifecycle(db: Session, admin: User, units: list[WorkUnit]) -> None:
    ctx = AuditContext.for_user(admin)
    product = _material(db, admin, "A12")
    blank = _material(db, admin, "A12-B", material_type="raw")
    v1 = service.create_version(db, ctx, product)
    assert (v1.version, v1.status) == (1, RoutingStatus.DRAFT)
    with pytest.raises(ServiceError) as exc:
        service.validate(db, ctx, v1)
    assert exc.value.key == "routing.no_operation"
    service.add_operation(db, ctx, v1, _op(20, units[1]))
    service.add_operation(db, ctx, v1, _op(10, units[0]))
    assert [op.sequence for op in v1.operations] == [10, 20]
    with pytest.raises(ConflictError):
        service.add_operation(db, ctx, v1, _op(10, units[1]))
    service.add_bom_line(
        db, ctx, v1, BomLineData(component_id=blank.id, quantity=Decimal(1), operation_sequence=10)
    )
    with pytest.raises(ConflictError):
        service.create_version(db, ctx, product)  # one draft at a time
    service.validate(db, ctx, v1)
    db.commit()
    assert v1.status == RoutingStatus.VALIDATED and v1.validated_by_id == admin.id
    assert service.validated_routing(db, product.id) is v1

    # A validated version is locked: changing it means a new version.
    with pytest.raises(ConflictError) as exc2:
        service.add_operation(db, ctx, v1, _op(30, units[0]))
    assert exc2.value.key == "routing.not_draft"
    v2 = service.create_version(db, ctx, product)
    assert v2.version == 2
    assert [op.sequence for op in v2.operations] == [10, 20]
    assert v2.bom_lines[0].operation is not None
    assert v2.bom_lines[0].operation.id == v2.operations[0].id  # copied, not shared
    service.update_operation(db, ctx, v2, v2.operations[0].id, _op(10, units[0], "0.4"))
    service.validate(db, ctx, v2)
    db.commit()
    db.refresh(v1)
    assert v1.status == RoutingStatus.OBSOLETE
    assert v1.operations[0].standard_time == Decimal("0.5")  # old version unchanged
    assert service.validated_routing(db, product.id) is v2

    service.make_obsolete(db, ctx, v2)
    db.commit()
    assert service.validated_routing(db, product.id) is None
    actions = db.scalars(select(AuditEntry.action).where(AuditEntry.entity_type == "routing")).all()
    assert {"create", "operation_add", "bom_add", "operation_update", "status_change"} <= set(
        actions
    )


def test_draft_can_be_deleted(db: Session, admin: User, units: list[WorkUnit]) -> None:
    ctx = AuditContext.for_user(admin)
    product = _material(db, admin, "A12")
    draft = service.create_version(db, ctx, product)
    op = service.add_operation(db, ctx, draft, _op(10, units[0]))
    comp = _material(db, admin, "C1")
    service.add_bom_line(
        db,
        ctx,
        draft,
        BomLineData(component_id=comp.id, quantity=Decimal(2), operation_sequence=10),
    )
    service.remove_operation(db, ctx, draft, op.id)
    assert draft.bom_lines[0].operation is None
    service.delete_draft(db, ctx, draft)
    db.commit()
    assert service.list_routings(db, ctx, product) == []


def test_bom_rules(db: Session, admin: User, units: list[WorkUnit]) -> None:
    ctx = AuditContext.for_user(admin)
    top = _material(db, admin, "TOP")
    sub = _material(db, admin, "SUB", material_type="semi_finished")
    draft = service.create_version(db, ctx, top)
    with pytest.raises(ServiceError):
        service.add_bom_line(db, ctx, draft, BomLineData(component_id=top.id, quantity=Decimal(1)))
    service.add_bom_line(db, ctx, draft, BomLineData(component_id=sub.id, quantity=Decimal(1)))
    with pytest.raises(ConflictError):
        service.add_bom_line(db, ctx, draft, BomLineData(component_id=sub.id, quantity=Decimal(1)))
    service.add_operation(db, ctx, draft, _op(10, units[0]))
    service.validate(db, ctx, draft)
    # SUB cannot contain TOP: that would make a loop.
    sub_draft = service.create_version(db, ctx, sub)
    with pytest.raises(ServiceError) as exc:
        service.add_bom_line(
            db, ctx, sub_draft, BomLineData(component_id=top.id, quantity=Decimal(1))
        )
    assert exc.value.key == "routing.bom_cycle"


def test_archived_station_blocks_validation(
    db: Session, admin: User, units: list[WorkUnit]
) -> None:
    ctx = AuditContext.for_user(admin)
    product = _material(db, admin, "A12")
    draft = service.create_version(db, ctx, product)
    service.add_operation(db, ctx, draft, _op(10, units[0]))
    plant.set_archived(db, ctx, Level.WORK_UNIT, units[0].id, True)
    assert service.validation_errors(db, draft) == ["routing.work_unit_archived"]
    plant.set_archived(db, ctx, Level.WORK_UNIT, units[0].id, False)
    service.validate(db, ctx, draft)
    # A station used by a validated routing cannot be archived.
    with pytest.raises(ConflictError) as exc:
        plant.set_archived(db, ctx, Level.WORK_UNIT, units[0].id, True)
    assert exc.value.key == "plant.used_by_routing"


def test_parameters_parsing() -> None:
    assert parse_parameters("length: 120 mm\n\nprogram = A12-OP20\nclean") == [
        Parameter(name="length", value="120 mm"),
        Parameter(name="program", value="A12-OP20"),
        Parameter(name="clean", value=""),
    ]
