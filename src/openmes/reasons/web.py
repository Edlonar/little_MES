"""Downtime and scrap reasons page (M-13)."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Form
from fastapi.responses import HTMLResponse, Response
from pydantic import ValidationError

from openmes.core.errors import ServiceError
from openmes.plant import service as plant
from openmes.reasons import service
from openmes.reasons.models import ReasonKind
from openmes.reasons.schemas import CategoryCreate, CategoryData, ReasonData
from openmes.users.permissions import Permission
from openmes.web.context import RequestContext, get_context, requires, verify_csrf
from openmes.web.forms import done, failed, parse_uuid
from openmes.web.templating import render

router = APIRouter(dependencies=[Depends(verify_csrf)])
can_manage = requires(Permission.MANAGE_MASTER_DATA)
URL = "/referential/reasons"


def _url(kind: str, anchor: uuid.UUID | None = None) -> str:
    return f"{URL}?kind={kind}" + (f"#r-{anchor}" if anchor else "")


@router.get(URL, response_class=HTMLResponse)
def reasons_page(kind: str = "downtime", ctx: RequestContext = Depends(get_context)) -> Response:
    selected = ReasonKind(kind) if kind in set(ReasonKind) else ReasonKind.DOWNTIME
    return render(
        ctx.request,
        "referential/reasons.html",
        lang=ctx.lang,
        user=ctx.user,
        tab="reasons",
        kind=selected.value,
        kinds=list(ReasonKind),
        categories=service.list_tree(ctx.db, ctx.audit, selected),
        work_units=plant.list_work_units(ctx.db, ctx.audit, usable_only=True),
    )


@router.post(f"{URL}/defaults")
def load_defaults(ctx: RequestContext = Depends(can_manage)) -> Response:
    count = service.load_defaults(ctx.db, ctx.audit, ctx.user.site.default_language)
    return done(ctx, URL, "reason.defaults_loaded", n=count)


@router.post(f"{URL}/categories")
def create_category(
    kind: Annotated[str, Form()],
    code: Annotated[str, Form()],
    name: Annotated[str, Form()],
    planned: Annotated[bool, Form()] = False,
    ctx: RequestContext = Depends(can_manage),
) -> Response:
    try:
        data = CategoryCreate.model_validate(
            {"kind": kind, "code": code, "name": name, "planned": planned}
        )
        category = service.create_category(ctx.db, ctx.audit, data)
    except ValidationError:
        return failed(ctx, _url(kind), "error.invalid_input")
    except ServiceError as exc:
        return failed(ctx, _url(kind), exc.key, **exc.params)
    return done(ctx, _url(kind, category.id), "message.created", name=category.code)


@router.post(URL + "/categories/{category_id}")
def update_category(
    category_id: uuid.UUID,
    code: Annotated[str, Form()],
    name: Annotated[str, Form()],
    planned: Annotated[bool, Form()] = False,
    ctx: RequestContext = Depends(can_manage),
) -> Response:
    category = service.get_category(ctx.db, ctx.audit, category_id)
    back = _url(category.kind, category.id)
    try:
        data = CategoryData(code=code, name=name, planned=planned)
        service.update_category(ctx.db, ctx.audit, category_id, data)
    except ValidationError:
        return failed(ctx, back, "error.invalid_input")
    except ServiceError as exc:
        return failed(ctx, back, exc.key, **exc.params)
    return done(ctx, back)


@router.post(URL + "/categories/{category_id}/{action}")
def category_action(
    category_id: uuid.UUID, action: str, ctx: RequestContext = Depends(can_manage)
) -> Response:
    category = service.get_category(ctx.db, ctx.audit, category_id)
    back = _url(category.kind, category.id)
    try:
        if action in {"archive", "restore"}:
            service.set_category_archived(ctx.db, ctx.audit, category_id, action == "archive")
        elif action in {"up", "down"}:
            service.move_category(ctx.db, ctx.audit, category_id, 1 if action == "down" else -1)
        else:
            return failed(ctx, back, "error.not_found")
    except ServiceError as exc:
        return failed(ctx, back, exc.key, **exc.params)
    return done(
        ctx, back, f"message.{action}d" if action in {"archive", "restore"} else "message.saved"
    )


def _reason_data(
    category_id: str, code: str, name: str, work_unit_ids: list[str] | None
) -> ReasonData:
    return ReasonData.model_validate(
        {
            "category_id": parse_uuid(category_id),
            "code": code,
            "name": name,
            "work_unit_ids": [u for u in (parse_uuid(v) for v in work_unit_ids or []) if u],
        }
    )


@router.post(URL)
def create_reason(
    category_id: Annotated[str, Form()],
    code: Annotated[str, Form()],
    name: Annotated[str, Form()],
    work_unit_ids: Annotated[list[str] | None, Form()] = None,
    kind: Annotated[str, Form()] = "downtime",
    ctx: RequestContext = Depends(can_manage),
) -> Response:
    try:
        reason = service.create_reason(
            ctx.db, ctx.audit, _reason_data(category_id, code, name, work_unit_ids)
        )
    except ValidationError:
        return failed(ctx, _url(kind), "error.invalid_input")
    except ServiceError as exc:
        return failed(ctx, _url(kind), exc.key, **exc.params)
    return done(ctx, _url(reason.kind, reason.id), "message.created", name=reason.code)


@router.post(URL + "/{reason_id}")
def update_reason(
    reason_id: uuid.UUID,
    category_id: Annotated[str, Form()],
    code: Annotated[str, Form()],
    name: Annotated[str, Form()],
    work_unit_ids: Annotated[list[str] | None, Form()] = None,
    ctx: RequestContext = Depends(can_manage),
) -> Response:
    reason = service.get_reason(ctx.db, ctx.audit, reason_id)
    back = _url(reason.kind, reason.id)
    try:
        service.update_reason(
            ctx.db, ctx.audit, reason_id, _reason_data(category_id, code, name, work_unit_ids)
        )
    except ValidationError:
        return failed(ctx, back, "error.invalid_input")
    except ServiceError as exc:
        return failed(ctx, back, exc.key, **exc.params)
    return done(ctx, back)


@router.post(URL + "/{reason_id}/{action}")
def reason_action(
    reason_id: uuid.UUID, action: str, ctx: RequestContext = Depends(can_manage)
) -> Response:
    reason = service.get_reason(ctx.db, ctx.audit, reason_id)
    back = _url(reason.kind, reason.id)
    try:
        if action in {"archive", "restore"}:
            service.set_reason_archived(ctx.db, ctx.audit, reason_id, action == "archive")
        elif action in {"up", "down"}:
            service.move_reason(ctx.db, ctx.audit, reason_id, 1 if action == "down" else -1)
        else:
            return failed(ctx, back, "error.not_found")
    except ServiceError as exc:
        return failed(ctx, back, exc.key, **exc.params)
    return done(
        ctx, back, f"message.{action}d" if action in {"archive", "restore"} else "message.saved"
    )
