from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from openmes.audit.models import AuditEntry
from openmes.audit.service import AuditContext
from openmes.core.errors import ConflictError, PermissionDeniedError, ServiceError
from openmes.materials import service as materials
from openmes.materials.models import MaterialDefinition
from openmes.materials.schemas import MaterialCreate
from openmes.users.models import User
from openmes.workorders import service
from openmes.workorders.lifecycle import Action, available_actions
from openmes.workorders.models import WorkOrder, WorkOrderStatus
from openmes.workorders.schemas import WorkOrderCreate
from tests.conftest import make_producible


@pytest.fixture
def material(db: Session, admin: User) -> MaterialDefinition:
    m = materials.create_material(
        db, AuditContext.for_user(admin), MaterialCreate(code="BRKT-01", name="Bracket")
    )
    db.commit()
    make_producible(db, admin, m.id)
    return m


@pytest.fixture
def work_order(db: Session, lead: User, material: MaterialDefinition) -> WorkOrder:
    wo = service.create_work_order(
        db,
        AuditContext.for_user(lead),
        WorkOrderCreate(material_id=material.id, quantity=Decimal("100")),
    )
    db.commit()
    return wo


def test_create_generates_number_and_audits(
    db: Session, lead: User, work_order: WorkOrder, material: MaterialDefinition
) -> None:
    assert work_order.number == "WO-000001"
    assert work_order.status == WorkOrderStatus.CREATED
    second = service.create_work_order(
        db,
        AuditContext.for_user(lead),
        WorkOrderCreate(material_id=material.id, quantity=Decimal("5")),
    )
    assert second.number == "WO-000002"
    entry = db.scalars(select(AuditEntry).where(AuditEntry.entity_id == str(work_order.id))).one()
    assert entry.action == "create"
    assert entry.after is not None and entry.after["material"] == "BRKT-01"


def test_duplicate_number_is_rejected(
    db: Session, lead: User, work_order: WorkOrder, material: MaterialDefinition
) -> None:
    with pytest.raises(ConflictError):
        service.create_work_order(
            db,
            AuditContext.for_user(lead),
            WorkOrderCreate(number="WO-000001", material_id=material.id, quantity=Decimal(1)),
        )


def test_operator_cannot_create(db: Session, operator: User, material: MaterialDefinition) -> None:
    with pytest.raises(PermissionDeniedError):
        service.create_work_order(
            db,
            AuditContext.for_user(operator),
            WorkOrderCreate(material_id=material.id, quantity=Decimal(1)),
        )


def test_full_lifecycle_is_audited(
    db: Session, lead: User, operator: User, work_order: WorkOrder
) -> None:
    lead_ctx, op_ctx = AuditContext.for_user(lead), AuditContext.for_user(operator)
    service.apply_transition(db, lead_ctx, work_order, Action.PLAN)
    service.apply_transition(db, lead_ctx, work_order, Action.RELEASE)
    service.apply_transition(db, op_ctx, work_order, Action.START)
    assert work_order.actual_start is not None
    service.apply_transition(db, lead_ctx, work_order, Action.SUSPEND, "Missing material")
    service.apply_transition(db, lead_ctx, work_order, Action.RESUME)
    service.apply_transition(db, op_ctx, work_order, Action.COMPLETE)
    assert work_order.actual_end is not None
    service.apply_transition(db, lead_ctx, work_order, Action.CLOSE)
    db.commit()
    assert work_order.status == WorkOrderStatus.CLOSED
    assert available_actions(work_order.status) == []

    changes = db.scalars(
        select(AuditEntry)
        .where(AuditEntry.entity_id == str(work_order.id), AuditEntry.action == "status_change")
        .order_by(AuditEntry.occurred_at)
    ).all()
    assert [c.after["status"] for c in changes if c.after] == [
        "planned",
        "released",
        "in_progress",
        "suspended",
        "in_progress",
        "completed",
        "closed",
    ]
    suspended = changes[3]
    assert suspended.reason == "Missing material"
    assert suspended.username == "lead"


def test_invalid_transition_is_rejected(db: Session, lead: User, work_order: WorkOrder) -> None:
    with pytest.raises(ConflictError):
        service.apply_transition(db, AuditContext.for_user(lead), work_order, Action.CLOSE)
    assert work_order.status == WorkOrderStatus.CREATED


def test_reason_required_for_cancel(db: Session, lead: User, work_order: WorkOrder) -> None:
    ctx = AuditContext.for_user(lead)
    with pytest.raises(ServiceError) as exc:
        service.apply_transition(db, ctx, work_order, Action.CANCEL, "   ")
    assert exc.value.key == "work_order.reason_required"
    service.apply_transition(db, ctx, work_order, Action.CANCEL, "Customer cancelled")
    assert work_order.status == WorkOrderStatus.CANCELLED


def test_operator_cannot_release(db: Session, operator: User, work_order: WorkOrder) -> None:
    with pytest.raises(PermissionDeniedError):
        service.apply_transition(db, AuditContext.for_user(operator), work_order, Action.RELEASE)


def test_only_admin_manages_materials(db: Session, lead: User) -> None:
    with pytest.raises(PermissionDeniedError):
        materials.create_material(
            db, AuditContext.for_user(lead), MaterialCreate(code="X", name="X")
        )


def test_filter_by_status(db: Session, lead: User, work_order: WorkOrder) -> None:
    ctx = AuditContext.for_user(lead)
    assert service.list_work_orders(db, ctx, WorkOrderStatus.CREATED) == [work_order]
    assert service.list_work_orders(db, ctx, WorkOrderStatus.RELEASED) == []


def test_material_without_validated_routing_is_refused(
    db: Session, admin: User, lead: User
) -> None:
    bare = materials.create_material(
        db, AuditContext.for_user(admin), MaterialCreate(code="BARE", name="No routing")
    )
    db.commit()
    with pytest.raises(ServiceError) as exc:
        service.create_work_order(
            db,
            AuditContext.for_user(lead),
            WorkOrderCreate(material_id=bare.id, quantity=Decimal(1)),
        )
    assert exc.value.key == "work_order.no_validated_routing"
