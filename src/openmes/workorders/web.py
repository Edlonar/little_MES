import uuid
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import ValidationError

from openmes.core.errors import ServiceError
from openmes.materials import service as materials
from openmes.users.permissions import Permission
from openmes.web.context import RequestContext, get_context, requires, verify_csrf
from openmes.web.templating import render
from openmes.workorders import service
from openmes.workorders.lifecycle import TRANSITIONS, Action, available_actions
from openmes.workorders.models import WorkOrder, WorkOrderStatus
from openmes.workorders.schemas import WorkOrderCreate

router = APIRouter(dependencies=[Depends(verify_csrf)])
can_manage = requires(Permission.MANAGE_WORK_ORDERS)


def _actions_for(ctx: RequestContext, wo: WorkOrder) -> list[tuple[Action, bool]]:
    """Actions the current user may run, with a flag telling whether a reason is required."""
    return [
        (action, TRANSITIONS[action].reason_required)
        for action in available_actions(wo.status)
        if ctx.user.can(TRANSITIONS[action].permission)
    ]


@router.get("/", include_in_schema=False)
def home(ctx: RequestContext = Depends(get_context)) -> Response:
    return RedirectResponse("/work-orders", status_code=303)


@router.get("/work-orders", response_class=HTMLResponse)
def work_orders_page(
    status: str | None = None, ctx: RequestContext = Depends(get_context)
) -> Response:
    selected = WorkOrderStatus(status) if status in set(WorkOrderStatus) else None
    orders = service.list_work_orders(ctx.db, ctx.audit, selected)
    template = (
        "work_orders/_rows.html"
        if ctx.request.headers.get("hx-request")
        else "work_orders/list.html"
    )
    return render(
        ctx.request,
        template,
        lang=ctx.lang,
        user=ctx.user,
        orders=orders,
        statuses=list(WorkOrderStatus),
        selected=selected.value if selected else "",
    )


def _new_page(ctx: RequestContext, status_code: int = 200, **extra: Any) -> Response:
    return render(
        ctx.request,
        "work_orders/new.html",
        lang=ctx.lang,
        user=ctx.user,
        materials=materials.list_materials(ctx.db, ctx.audit, active_only=True),
        status_code=status_code,
        **extra,
    )


@router.get("/work-orders/new", response_class=HTMLResponse)
def new_work_order_page(ctx: RequestContext = Depends(can_manage)) -> Response:
    return _new_page(ctx, form={})


def _local_to_utc(value: str, tz: str) -> datetime | None:
    """Parse an ``<input type="datetime-local">`` value given in the site's timezone."""
    if not value:
        return None
    from zoneinfo import ZoneInfo

    return datetime.fromisoformat(value).replace(tzinfo=ZoneInfo(tz)).astimezone(UTC)


@router.post("/work-orders", response_class=HTMLResponse)
def create_work_order(
    material_id: Annotated[str, Form()],
    quantity: Annotated[str, Form()],
    number: Annotated[str, Form()] = "",
    priority: Annotated[str, Form()] = "0",
    planned_start: Annotated[str, Form()] = "",
    planned_end: Annotated[str, Form()] = "",
    notes: Annotated[str, Form()] = "",
    ctx: RequestContext = Depends(can_manage),
) -> Response:
    form = {
        "material_id": material_id,
        "quantity": quantity,
        "number": number,
        "priority": priority,
        "planned_start": planned_start,
        "planned_end": planned_end,
        "notes": notes,
    }
    tz = ctx.user.site.timezone
    try:
        data = WorkOrderCreate(
            number=number or None,
            material_id=uuid.UUID(material_id),
            quantity=Decimal(quantity.replace(",", ".")),
            priority=int(priority or 0),
            planned_start=_local_to_utc(planned_start, tz),
            planned_end=_local_to_utc(planned_end, tz),
            notes=notes,
        )
    except (ValueError, InvalidOperation, ValidationError):
        return _new_page(ctx, 400, error=ctx.t("error.invalid_input"), form=form)
    try:
        wo = service.create_work_order(ctx.db, ctx.audit, data)
    except ServiceError as exc:
        ctx.db.rollback()
        return _new_page(ctx, 400, error=ctx.t(exc.key, **exc.params), form=form)
    ctx.db.commit()
    return RedirectResponse(f"/work-orders/{wo.id}", status_code=303)


@router.get("/work-orders/{work_order_id}", response_class=HTMLResponse)
def work_order_page(
    work_order_id: uuid.UUID, ctx: RequestContext = Depends(get_context)
) -> Response:
    wo = service.get_work_order(ctx.db, ctx.audit, work_order_id)
    return render(
        ctx.request,
        "work_orders/detail.html",
        lang=ctx.lang,
        user=ctx.user,
        wo=wo,
        actions=_actions_for(ctx, wo),
    )


@router.post("/work-orders/{work_order_id}/transitions", response_class=HTMLResponse)
def transition(
    work_order_id: uuid.UUID,
    action: Annotated[Action, Form()],
    reason: Annotated[str, Form()] = "",
    ctx: RequestContext = Depends(get_context),
) -> Response:
    wo = service.get_work_order(ctx.db, ctx.audit, work_order_id)
    error = None
    try:
        service.apply_transition(ctx.db, ctx.audit, wo, action, reason)
        ctx.db.commit()
    except ServiceError as exc:
        ctx.db.rollback()
        error = ctx.t(exc.key, **exc.params)
        wo = service.get_work_order(ctx.db, ctx.audit, work_order_id)
    if ctx.request.headers.get("hx-request"):
        return render(
            ctx.request,
            "work_orders/_status.html",
            lang=ctx.lang,
            user=ctx.user,
            wo=wo,
            actions=_actions_for(ctx, wo),
            error=error,
        )
    return RedirectResponse(f"/work-orders/{wo.id}", status_code=303)
