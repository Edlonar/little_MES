"""Materials, routings and BOMs pages (M-12, "Materials and routings" tab)."""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import ValidationError

from openmes.core.errors import ServiceError
from openmes.materials import service
from openmes.materials.models import MaterialType, RoutingStatus, TrackingRule
from openmes.materials.schemas import (
    BomLineData,
    MaterialCreate,
    MaterialUpdate,
    OperationData,
    format_parameters,
    parse_parameters,
)
from openmes.plant import service as plant
from openmes.users.permissions import Permission
from openmes.web.context import RequestContext, get_context, requires, verify_csrf
from openmes.web.forms import done, failed, parse_decimal
from openmes.web.templating import render

router = APIRouter(dependencies=[Depends(verify_csrf)])
can_manage = requires(Permission.MANAGE_MASTER_DATA)


def _page(ctx: RequestContext, status_code: int = 200, q: str = "", **extra: Any) -> Response:
    return render(
        ctx.request,
        "materials/list.html",
        lang=ctx.lang,
        user=ctx.user,
        tab="materials",
        q=q,
        materials=service.list_materials(ctx.db, ctx.audit, search=q or None),
        material_types=list(MaterialType),
        tracking_rules=list(TrackingRule),
        status_code=status_code,
        **extra,
    )


@router.get("/materials", response_class=HTMLResponse)
def materials_page(q: str = "", ctx: RequestContext = Depends(get_context)) -> Response:
    return _page(ctx, q=q)


@router.post("/materials", response_class=HTMLResponse)
def create_material(
    code: Annotated[str, Form()],
    name: Annotated[str, Form()],
    unit: Annotated[str, Form()] = "pcs",
    material_type: Annotated[str, Form()] = MaterialType.FINISHED.value,
    tracking: Annotated[str, Form()] = TrackingRule.NONE.value,
    ctx: RequestContext = Depends(requires(Permission.MANAGE_MASTER_DATA)),
) -> Response:
    form = {
        "code": code,
        "name": name,
        "unit": unit,
        "material_type": material_type,
        "tracking": tracking,
    }
    try:
        data = MaterialCreate.model_validate(form)
        material = service.create_material(ctx.db, ctx.audit, data)
    except ValidationError:
        return _page(ctx, 400, error=ctx.t("error.invalid_input"), form=form)
    except ServiceError as exc:
        ctx.db.rollback()
        return _page(ctx, 400, error=ctx.t(exc.key, **exc.params), form=form)
    ctx.db.commit()
    return RedirectResponse(f"/materials/{material.id}", status_code=303)


@router.get("/materials/{material_id}", response_class=HTMLResponse)
def material_page(
    material_id: uuid.UUID, version: int | None = None, ctx: RequestContext = Depends(get_context)
) -> Response:
    material = service.get_material(ctx.db, ctx.audit, material_id)
    routings = service.list_routings(ctx.db, ctx.audit, material)
    selected = None
    if version is not None:
        selected = next((r for r in routings if r.version == version), None)
    if selected is None:
        # Default: the draft being prepared, else the validated version, else the latest.
        selected = next((r for r in routings if r.status == RoutingStatus.DRAFT.value), None)
        selected = selected or next(
            (r for r in routings if r.status == RoutingStatus.VALIDATED.value), None
        )
        selected = selected or (routings[0] if routings else None)
    return render(
        ctx.request,
        "materials/detail.html",
        lang=ctx.lang,
        user=ctx.user,
        tab="materials",
        material=material,
        routings=routings,
        routing=selected,
        has_draft=any(r.status == RoutingStatus.DRAFT.value for r in routings),
        validation_errors=service.validation_errors(ctx.db, selected)
        if selected is not None and selected.is_editable
        else [],
        work_units=plant.list_work_units(ctx.db, ctx.audit, usable_only=True),
        components=[
            m
            for m in service.list_materials(ctx.db, ctx.audit, active_only=True)
            if m.id != material.id
        ],
        material_types=list(MaterialType),
        tracking_rules=list(TrackingRule),
        format_parameters=format_parameters,
    )


def _material_url(material_id: uuid.UUID, version: int | None = None) -> str:
    return f"/materials/{material_id}" + (f"?version={version}" if version else "")


@router.post("/materials/{material_id}")
def update_material(
    material_id: uuid.UUID,
    name: Annotated[str, Form()],
    unit: Annotated[str, Form()],
    material_type: Annotated[str, Form()],
    tracking: Annotated[str, Form()],
    ctx: RequestContext = Depends(can_manage),
) -> Response:
    back = _material_url(material_id)
    material = service.get_material(ctx.db, ctx.audit, material_id)
    try:
        data = MaterialUpdate.model_validate(
            {"name": name, "unit": unit, "material_type": material_type, "tracking": tracking}
        )
        service.update_material(ctx.db, ctx.audit, material, data)
    except ValidationError:
        return failed(ctx, back, "error.invalid_input")
    except ServiceError as exc:
        return failed(ctx, back, exc.key, **exc.params)
    return done(ctx, back)


@router.post("/materials/{material_id}/archive")
def archive_material(material_id: uuid.UUID, ctx: RequestContext = Depends(can_manage)) -> Response:
    material = service.get_material(ctx.db, ctx.audit, material_id)
    service.set_material_active(ctx.db, ctx.audit, material, False)
    return done(ctx, _material_url(material_id), "message.archived")


@router.post("/materials/{material_id}/restore")
def restore_material(material_id: uuid.UUID, ctx: RequestContext = Depends(can_manage)) -> Response:
    material = service.get_material(ctx.db, ctx.audit, material_id)
    service.set_material_active(ctx.db, ctx.audit, material, True)
    return done(ctx, _material_url(material_id), "message.restored")


@router.post("/materials/{material_id}/versions")
def new_version(material_id: uuid.UUID, ctx: RequestContext = Depends(can_manage)) -> Response:
    material = service.get_material(ctx.db, ctx.audit, material_id)
    try:
        draft = service.create_version(ctx.db, ctx.audit, material)
    except ServiceError as exc:
        return failed(ctx, _material_url(material_id), exc.key, **exc.params)
    return done(
        ctx,
        _material_url(material_id, draft.version),
        "routing.draft_created",
        version=draft.version,
    )


def _operation_data(
    sequence: int,
    name: str,
    work_unit_id: str,
    standard_time: str,
    setup_time: str,
    parameters: str,
    instructions: str,
) -> OperationData:
    return OperationData(
        sequence=sequence,
        name=name,
        work_unit_id=uuid.UUID(work_unit_id),
        standard_time=parse_decimal(standard_time),
        setup_time=parse_decimal(setup_time),
        parameters=parse_parameters(parameters),
        instructions=instructions,
    )


@router.post("/routings/{routing_id}/operations")
def add_operation(
    routing_id: uuid.UUID,
    sequence: Annotated[int, Form()],
    name: Annotated[str, Form()],
    work_unit_id: Annotated[str, Form()],
    standard_time: Annotated[str, Form()],
    setup_time: Annotated[str, Form()] = "0",
    parameters: Annotated[str, Form()] = "",
    instructions: Annotated[str, Form()] = "",
    ctx: RequestContext = Depends(can_manage),
) -> Response:
    routing = service.get_routing(ctx.db, ctx.audit, routing_id)
    back = _material_url(routing.material_id, routing.version)
    try:
        data = _operation_data(
            sequence, name, work_unit_id, standard_time, setup_time, parameters, instructions
        )
        service.add_operation(ctx.db, ctx.audit, routing, data)
    except (ValidationError, ValueError):
        return failed(ctx, back, "error.invalid_input")
    except ServiceError as exc:
        return failed(ctx, back, exc.key, **exc.params)
    return done(ctx, back)


@router.post("/routings/{routing_id}/operations/{operation_id}")
def update_operation(
    routing_id: uuid.UUID,
    operation_id: uuid.UUID,
    sequence: Annotated[int, Form()],
    name: Annotated[str, Form()],
    work_unit_id: Annotated[str, Form()],
    standard_time: Annotated[str, Form()],
    setup_time: Annotated[str, Form()] = "0",
    parameters: Annotated[str, Form()] = "",
    instructions: Annotated[str, Form()] = "",
    ctx: RequestContext = Depends(can_manage),
) -> Response:
    routing = service.get_routing(ctx.db, ctx.audit, routing_id)
    back = _material_url(routing.material_id, routing.version)
    try:
        data = _operation_data(
            sequence, name, work_unit_id, standard_time, setup_time, parameters, instructions
        )
        service.update_operation(ctx.db, ctx.audit, routing, operation_id, data)
    except (ValidationError, ValueError):
        return failed(ctx, back, "error.invalid_input")
    except ServiceError as exc:
        return failed(ctx, back, exc.key, **exc.params)
    return done(ctx, back)


@router.post("/routings/{routing_id}/operations/{operation_id}/delete")
def remove_operation(
    routing_id: uuid.UUID, operation_id: uuid.UUID, ctx: RequestContext = Depends(can_manage)
) -> Response:
    routing = service.get_routing(ctx.db, ctx.audit, routing_id)
    back = _material_url(routing.material_id, routing.version)
    try:
        service.remove_operation(ctx.db, ctx.audit, routing, operation_id)
    except ServiceError as exc:
        return failed(ctx, back, exc.key, **exc.params)
    return done(ctx, back, "message.deleted")


@router.post("/routings/{routing_id}/bom")
def add_bom_line(
    routing_id: uuid.UUID,
    component_id: Annotated[str, Form()],
    quantity: Annotated[str, Form()],
    operation_sequence: Annotated[str, Form()] = "",
    ctx: RequestContext = Depends(can_manage),
) -> Response:
    routing = service.get_routing(ctx.db, ctx.audit, routing_id)
    back = _material_url(routing.material_id, routing.version)
    try:
        data = BomLineData(
            component_id=uuid.UUID(component_id),
            quantity=parse_decimal(quantity),
            operation_sequence=int(operation_sequence) if operation_sequence else None,
        )
        service.add_bom_line(ctx.db, ctx.audit, routing, data)
    except (ValidationError, ValueError):
        return failed(ctx, back, "error.invalid_input")
    except ServiceError as exc:
        return failed(ctx, back, exc.key, **exc.params)
    return done(ctx, back)


@router.post("/routings/{routing_id}/bom/{line_id}/delete")
def remove_bom_line(
    routing_id: uuid.UUID, line_id: uuid.UUID, ctx: RequestContext = Depends(can_manage)
) -> Response:
    routing = service.get_routing(ctx.db, ctx.audit, routing_id)
    back = _material_url(routing.material_id, routing.version)
    try:
        service.remove_bom_line(ctx.db, ctx.audit, routing, line_id)
    except ServiceError as exc:
        return failed(ctx, back, exc.key, **exc.params)
    return done(ctx, back, "message.deleted")


# Registered last: "{action}" would otherwise catch "operations" and "bom".
@router.post("/routings/{routing_id}/{action}")
def routing_action(
    routing_id: uuid.UUID, action: str, ctx: RequestContext = Depends(can_manage)
) -> Response:
    routing = service.get_routing(ctx.db, ctx.audit, routing_id)
    material_id, version = routing.material_id, routing.version
    back = _material_url(material_id, version)
    try:
        if action == "validate":
            service.validate(ctx.db, ctx.audit, routing)
        elif action == "obsolete":
            service.make_obsolete(ctx.db, ctx.audit, routing)
        elif action == "delete":
            service.delete_draft(ctx.db, ctx.audit, routing)
            back = _material_url(material_id)
        else:
            return failed(ctx, back, "error.not_found")
    except ServiceError as exc:
        return failed(ctx, back, exc.key, **exc.params)
    return done(ctx, back, f"routing.done.{action}", version=version)
