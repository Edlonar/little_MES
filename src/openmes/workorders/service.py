import uuid
from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from openmes.audit import service as audit
from openmes.audit.service import AuditContext
from openmes.core.db import utcnow
from openmes.core.errors import ConflictError, NotFoundError, ServiceError
from openmes.materials.models import MaterialDefinition
from openmes.users.permissions import Permission
from openmes.users.service import require
from openmes.workorders.lifecycle import TRANSITIONS, Action
from openmes.workorders.models import WorkOrder, WorkOrderStatus
from openmes.workorders.schemas import WorkOrderCreate

ENTITY = "work_order"


def list_work_orders(
    session: Session, ctx: AuditContext, status: WorkOrderStatus | None = None
) -> Sequence[WorkOrder]:
    require(ctx, Permission.VIEW_QUEUE)
    stmt = (
        select(WorkOrder)
        .where(WorkOrder.site_id == ctx.site_id)
        .order_by(WorkOrder.priority.desc(), WorkOrder.created_at.desc())
    )
    if status is not None:
        stmt = stmt.where(WorkOrder.status == status.value)
    return session.scalars(stmt).all()


def get_work_order(session: Session, ctx: AuditContext, work_order_id: uuid.UUID) -> WorkOrder:
    require(ctx, Permission.VIEW_QUEUE)
    wo = session.get(WorkOrder, work_order_id)
    if wo is None or wo.site_id != ctx.site_id:
        raise NotFoundError("error.not_found")
    return wo


def _next_number(session: Session, ctx: AuditContext) -> str:
    count = session.scalar(
        select(func.count()).select_from(WorkOrder).where(WorkOrder.site_id == ctx.site_id)
    )
    n = (count or 0) + 1
    while True:
        candidate = f"WO-{n:06d}"
        taken = session.scalar(
            select(WorkOrder.id).where(
                WorkOrder.site_id == ctx.site_id, WorkOrder.number == candidate
            )
        )
        if not taken:
            return candidate
        n += 1


def create_work_order(session: Session, ctx: AuditContext, data: WorkOrderCreate) -> WorkOrder:
    require(ctx, Permission.MANAGE_WORK_ORDERS)
    material = session.get(MaterialDefinition, data.material_id)
    if material is None or material.site_id != ctx.site_id or not material.is_active:
        raise ServiceError("work_order.material_invalid")
    from openmes.materials.service import has_validated_routing

    if not has_validated_routing(session, material.id):
        raise ServiceError("work_order.no_validated_routing")
    number = (data.number or "").strip() or _next_number(session, ctx)
    exists = session.scalar(
        select(WorkOrder.id).where(WorkOrder.site_id == ctx.site_id, WorkOrder.number == number)
    )
    if exists:
        raise ConflictError("work_order.number_taken", number=number)
    assert ctx.site_id is not None  # noqa: S101 - guaranteed by require()
    wo = WorkOrder(
        site_id=ctx.site_id,
        number=number,
        material=material,
        quantity=data.quantity,
        priority=data.priority,
        planned_start=data.planned_start,
        planned_end=data.planned_end,
        origin=data.origin.value,
        erp_reference=data.erp_reference,
        notes=data.notes,
    )
    session.add(wo)
    session.flush()
    audit.record(
        session,
        ctx,
        entity_type=ENTITY,
        entity_id=wo.id,
        action="create",
        after=wo.audit_snapshot(),
    )
    return wo


def apply_transition(
    session: Session,
    ctx: AuditContext,
    wo: WorkOrder,
    action: Action,
    reason: str | None = None,
) -> WorkOrder:
    transition = TRANSITIONS[action]
    require(ctx, transition.permission)
    current = WorkOrderStatus(wo.status)
    if current not in transition.sources:
        raise ConflictError(
            "work_order.transition_not_allowed", action=action.value, status=current.value
        )
    reason = (reason or "").strip() or None
    if transition.reason_required and not reason:
        raise ServiceError("work_order.reason_required")

    now = utcnow()
    wo.status = transition.target.value
    if transition.target is WorkOrderStatus.IN_PROGRESS and wo.actual_start is None:
        wo.actual_start = now
    if transition.target is WorkOrderStatus.COMPLETED:
        wo.actual_end = now
    audit.record(
        session,
        ctx,
        entity_type=ENTITY,
        entity_id=wo.id,
        action="status_change",
        before={"status": current.value},
        after={"status": wo.status, "transition": action.value},
        reason=reason,
    )
    return wo
