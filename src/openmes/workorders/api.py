import uuid

from fastapi import APIRouter, Depends

from openmes.web.context import RequestContext, get_context, verify_csrf
from openmes.workorders import service
from openmes.workorders.lifecycle import available_actions
from openmes.workorders.models import WorkOrder, WorkOrderStatus
from openmes.workorders.schemas import WorkOrderCreate, WorkOrderRead, WorkOrderTransition

router = APIRouter(prefix="/work-orders", tags=["work orders"], dependencies=[Depends(verify_csrf)])


def _read(wo: WorkOrder) -> WorkOrderRead:
    out = WorkOrderRead.model_validate(wo)
    out.available_actions = available_actions(wo.status)
    return out


@router.get("", response_model=list[WorkOrderRead])
def list_work_orders(
    status: WorkOrderStatus | None = None, ctx: RequestContext = Depends(get_context)
) -> list[WorkOrderRead]:
    return [_read(wo) for wo in service.list_work_orders(ctx.db, ctx.audit, status)]


@router.post("", response_model=WorkOrderRead, status_code=201)
def create_work_order(
    data: WorkOrderCreate, ctx: RequestContext = Depends(get_context)
) -> WorkOrderRead:
    wo = service.create_work_order(ctx.db, ctx.audit, data)
    ctx.db.commit()
    return _read(wo)


@router.get("/{work_order_id}", response_model=WorkOrderRead)
def get_work_order(
    work_order_id: uuid.UUID, ctx: RequestContext = Depends(get_context)
) -> WorkOrderRead:
    return _read(service.get_work_order(ctx.db, ctx.audit, work_order_id))


@router.post("/{work_order_id}/transitions", response_model=WorkOrderRead)
def transition(
    work_order_id: uuid.UUID,
    data: WorkOrderTransition,
    ctx: RequestContext = Depends(get_context),
) -> WorkOrderRead:
    wo = service.get_work_order(ctx.db, ctx.audit, work_order_id)
    service.apply_transition(ctx.db, ctx.audit, wo, data.action, data.reason)
    ctx.db.commit()
    return _read(wo)
