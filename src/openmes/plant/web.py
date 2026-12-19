"""Master data pages: plant hierarchy and shift calendars (M-12, Plant and Calendars tabs)."""

import uuid
from datetime import time
from typing import Annotated
from zoneinfo import available_timezones

from fastapi import APIRouter, Depends, Form
from fastapi.responses import HTMLResponse, Response
from pydantic import ValidationError

from openmes.core.errors import ServiceError
from openmes.plant import service
from openmes.plant.models import AVAILABLE_EXECUTION_MODELS, Level
from openmes.plant.schemas import NodeCreate, NodeUpdate, ShiftData, SiteUpdate
from openmes.users.permissions import Permission
from openmes.web.context import RequestContext, get_context, requires, verify_csrf
from openmes.web.forms import done, failed, parse_uuid, redirect
from openmes.web.templating import render

router = APIRouter(dependencies=[Depends(verify_csrf)])
can_manage = requires(Permission.MANAGE_MASTER_DATA)
PLANT_URL = "/referential/plant"
SHIFTS_URL = "/referential/shifts"
CHILD_LEVEL = {
    Level.AREA: Level.WORK_CENTER,
    Level.WORK_CENTER: Level.WORK_UNIT,
    Level.WORK_UNIT: Level.EQUIPMENT,
}
_TIMEZONES = sorted(available_timezones())


@router.get("/referential", include_in_schema=False)
def referential_home(ctx: RequestContext = Depends(get_context)) -> Response:
    return redirect(PLANT_URL)


@router.get(PLANT_URL, response_class=HTMLResponse)
def plant_page(ctx: RequestContext = Depends(get_context)) -> Response:
    return render(
        ctx.request,
        "referential/plant.html",
        lang=ctx.lang,
        user=ctx.user,
        tab="plant",
        site=service.get_site(ctx.db, ctx.audit),
        areas=service.get_tree(ctx.db, ctx.audit),
        child_level=CHILD_LEVEL,
        execution_models=AVAILABLE_EXECUTION_MODELS,
        timezones=_TIMEZONES,
    )


@router.post(f"{PLANT_URL}/site")
def update_site(
    name: Annotated[str, Form()],
    timezone: Annotated[str, Form()],
    default_language: Annotated[str, Form()],
    ctx: RequestContext = Depends(can_manage),
) -> Response:
    try:
        language = ctx.translator.supported(default_language) or "en"
        data = SiteUpdate(name=name, timezone=timezone, default_language=language)
        service.update_site(ctx.db, ctx.audit, data)
    except ValidationError:
        return failed(ctx, PLANT_URL, "error.invalid_input")
    except ServiceError as exc:
        return failed(ctx, PLANT_URL, exc.key, **exc.params)
    return done(ctx, PLANT_URL)


@router.post(f"{PLANT_URL}/nodes")
def create_node(
    level: Annotated[Level, Form()],
    code: Annotated[str, Form()],
    name: Annotated[str, Form()],
    parent_id: Annotated[str, Form()] = "",
    sort_order: Annotated[int, Form()] = 0,
    execution_model: Annotated[str, Form()] = "discrete",
    equipment_class: Annotated[str, Form()] = "",
    ctx: RequestContext = Depends(can_manage),
) -> Response:
    try:
        data = NodeCreate.model_validate(
            {
                "level": level,
                "parent_id": parse_uuid(parent_id),
                "code": code,
                "name": name,
                "sort_order": sort_order,
                "execution_model": execution_model,
                "equipment_class": equipment_class,
            }
        )
        node = service.create_node(ctx.db, ctx.audit, data)
    except ValidationError:
        return failed(ctx, PLANT_URL, "error.invalid_input")
    except ServiceError as exc:
        return failed(ctx, PLANT_URL, exc.key, **exc.params)
    return done(ctx, f"{PLANT_URL}#node-{node.id}", "message.created", name=node.code)


@router.post(PLANT_URL + "/{level}/{node_id}")
def update_node(
    level: Level,
    node_id: uuid.UUID,
    code: Annotated[str, Form()],
    name: Annotated[str, Form()],
    sort_order: Annotated[int, Form()] = 0,
    execution_model: Annotated[str, Form()] = "discrete",
    equipment_class: Annotated[str, Form()] = "",
    ctx: RequestContext = Depends(can_manage),
) -> Response:
    back = f"{PLANT_URL}#node-{node_id}"
    try:
        data = NodeUpdate.model_validate(
            {
                "code": code,
                "name": name,
                "sort_order": sort_order,
                "execution_model": execution_model,
                "equipment_class": equipment_class,
            }
        )
        service.update_node(ctx.db, ctx.audit, level, node_id, data)
    except ValidationError:
        return failed(ctx, back, "error.invalid_input")
    except ServiceError as exc:
        return failed(ctx, back, exc.key, **exc.params)
    return done(ctx, back)


@router.post(PLANT_URL + "/{level}/{node_id}/{action}")
def archive_node(
    level: Level,
    node_id: uuid.UUID,
    action: str,
    ctx: RequestContext = Depends(can_manage),
) -> Response:
    back = f"{PLANT_URL}#node-{node_id}"
    if action not in {"archive", "restore"}:
        return failed(ctx, back, "error.not_found")
    try:
        service.set_archived(ctx.db, ctx.audit, level, node_id, action == "archive")
    except ServiceError as exc:
        return failed(ctx, back, exc.key, **exc.params)
    return done(ctx, back, f"message.{action}d")


# --- Shifts ---------------------------------------------------------------------------


@router.get(SHIFTS_URL, response_class=HTMLResponse)
def shifts_page(ctx: RequestContext = Depends(get_context)) -> Response:
    shifts = service.list_shifts(ctx.db, ctx.audit)
    return render(
        ctx.request,
        "referential/shifts.html",
        lang=ctx.lang,
        user=ctx.user,
        tab="shifts",
        site=service.get_site(ctx.db, ctx.audit),
        shifts=shifts,
        weekly_minutes=sum(s.weekly_opening_minutes for s in shifts if not s.is_archived),
    )


def _shift_data(
    code: str, name: str, start_time: str, end_time: str, weekdays: list[str] | None, breaks: int
) -> ShiftData:
    return ShiftData(
        code=code,
        name=name,
        start_time=time.fromisoformat(start_time),
        end_time=time.fromisoformat(end_time),
        weekdays="".join(weekdays or []),
        break_minutes=breaks,
    )


@router.post(SHIFTS_URL)
def create_shift(
    code: Annotated[str, Form()],
    name: Annotated[str, Form()],
    start_time: Annotated[str, Form()],
    end_time: Annotated[str, Form()],
    weekdays: Annotated[list[str] | None, Form()] = None,
    break_minutes: Annotated[int, Form()] = 0,
    ctx: RequestContext = Depends(can_manage),
) -> Response:
    try:
        data = _shift_data(code, name, start_time, end_time, weekdays, break_minutes)
        shift = service.create_shift(ctx.db, ctx.audit, data)
    except (ValidationError, ValueError):
        return failed(ctx, SHIFTS_URL, "error.invalid_input")
    except ServiceError as exc:
        return failed(ctx, SHIFTS_URL, exc.key, **exc.params)
    return done(ctx, SHIFTS_URL, "message.created", name=shift.code)


@router.post(SHIFTS_URL + "/{shift_id}")
def update_shift(
    shift_id: uuid.UUID,
    code: Annotated[str, Form()],
    name: Annotated[str, Form()],
    start_time: Annotated[str, Form()],
    end_time: Annotated[str, Form()],
    weekdays: Annotated[list[str] | None, Form()] = None,
    break_minutes: Annotated[int, Form()] = 0,
    ctx: RequestContext = Depends(can_manage),
) -> Response:
    try:
        data = _shift_data(code, name, start_time, end_time, weekdays, break_minutes)
        service.update_shift(ctx.db, ctx.audit, shift_id, data)
    except (ValidationError, ValueError):
        return failed(ctx, SHIFTS_URL, "error.invalid_input")
    except ServiceError as exc:
        return failed(ctx, SHIFTS_URL, exc.key, **exc.params)
    return done(ctx, SHIFTS_URL)


@router.post(SHIFTS_URL + "/{shift_id}/{action}")
def archive_shift(
    shift_id: uuid.UUID, action: str, ctx: RequestContext = Depends(can_manage)
) -> Response:
    if action not in {"archive", "restore"}:
        return failed(ctx, SHIFTS_URL, "error.not_found")
    try:
        service.set_shift_archived(ctx.db, ctx.audit, shift_id, action == "archive")
    except ServiceError as exc:
        return failed(ctx, SHIFTS_URL, exc.key, **exc.params)
    return done(ctx, SHIFTS_URL, f"message.{action}d")
