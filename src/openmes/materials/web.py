"""Materials, routings and BOMs pages (M-12, "Materials and routings" tab)."""

import uuid
from collections.abc import Sequence
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import ValidationError

from openmes.core.errors import ServiceError
from openmes.materials import service
from openmes.materials.models import (
    Bom,
    DefinitionStatus,
    MaterialType,
    Routing,
    TrackingRule,
    VersionedDefinition,
)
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


def _pick[D: VersionedDefinition](versions: Sequence[D], wanted: int | None) -> D | None:
    """The asked version, else the draft being prepared, else the validated one, else the latest."""
    if wanted is not None:
        found = next((v for v in versions if v.version == wanted), None)
        if found is not None:
            return found
    for status in (DefinitionStatus.DRAFT, DefinitionStatus.VALIDATED):
        found = next((v for v in versions if v.status == status.value), None)
        if found is not None:
            return found
    return versions[0] if versions else None


@router.get("/materials/{material_id}", response_class=HTMLResponse)
def material_page(
    material_id: uuid.UUID,
    routing: int | None = None,
    bom: int | None = None,
    ctx: RequestContext = Depends(get_context),
) -> Response:
    material = service.get_material(ctx.db, ctx.audit, material_id)
    routings = service.list_routings(ctx.db, ctx.audit, material)
    boms = service.list_boms(ctx.db, ctx.audit, material)
    selected_routing = _pick(routings, routing)
    selected_bom = _pick(boms, bom)
    # Name of the consuming operations, taken from the validated routing (else the shown one).
    reference = service.validated_routing(ctx.db, material.id) or selected_routing
    operation_names = {op.sequence: op.name for op in reference.operations} if reference else {}

    def errors(doc: Routing | Bom | None) -> list[str]:
        if doc is None or not doc.is_editable:
            return []
        return service.validation_errors(ctx.db, doc)

    return render(
        ctx.request,
        "materials/detail.html",
        lang=ctx.lang,
        user=ctx.user,
        tab="materials",
        material=material,
        routings=routings,
        boms=boms,
        routing=selected_routing,
        bom=selected_bom,
        routing_errors=errors(selected_routing),
        bom_errors=errors(selected_bom),
        operation_names=operation_names,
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


def _material_url(material_id: uuid.UUID, doc: Routing | Bom | None = None) -> str:
    url = f"/materials/{material_id}"
    if isinstance(doc, Routing):
        return f"{url}?routing={doc.version}#routing"
    if isinstance(doc, Bom):
        return f"{url}?bom={doc.version}#bom"
    return url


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


@router.post("/materials/{material_id}/{kind}/new")
def new_version(
    material_id: uuid.UUID, kind: str, ctx: RequestContext = Depends(can_manage)
) -> Response:
    material = service.get_material(ctx.db, ctx.audit, material_id)
    model: type[Routing] | type[Bom] = Bom if kind == "boms" else Routing
    try:
        draft = service.create_version(ctx.db, ctx.audit, model, material)
    except ServiceError as exc:
        return failed(ctx, _material_url(material_id), exc.key, **exc.params)
    return done(
        ctx, _material_url(material_id, draft), "routing.draft_created", version=draft.version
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
    back = _material_url(routing.material_id, routing)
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
    back = _material_url(routing.material_id, routing)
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
    back = _material_url(routing.material_id, routing)
    try:
        service.remove_operation(ctx.db, ctx.audit, routing, operation_id)
    except ServiceError as exc:
        return failed(ctx, back, exc.key, **exc.params)
    return done(ctx, back, "message.deleted")


@router.post("/boms/{bom_id}/lines")
def add_bom_line(
    bom_id: uuid.UUID,
    component_id: Annotated[str, Form()],
    quantity: Annotated[str, Form()],
    operation_sequence: Annotated[str, Form()] = "",
    ctx: RequestContext = Depends(can_manage),
) -> Response:
    bom = service.get_bom(ctx.db, ctx.audit, bom_id)
    back = _material_url(bom.material_id, bom)
    try:
        data = BomLineData(
            component_id=uuid.UUID(component_id),
            quantity=parse_decimal(quantity),
            operation_sequence=int(operation_sequence) if operation_sequence.strip() else None,
        )
        service.add_bom_line(ctx.db, ctx.audit, bom, data)
    except (ValidationError, ValueError):
        return failed(ctx, back, "error.invalid_input")
    except ServiceError as exc:
        return failed(ctx, back, exc.key, **exc.params)
    return done(ctx, back)


@router.post("/boms/{bom_id}/lines/{line_id}/delete")
def remove_bom_line(
    bom_id: uuid.UUID, line_id: uuid.UUID, ctx: RequestContext = Depends(can_manage)
) -> Response:
    bom = service.get_bom(ctx.db, ctx.audit, bom_id)
    back = _material_url(bom.material_id, bom)
    try:
        service.remove_bom_line(ctx.db, ctx.audit, bom, line_id)
    except ServiceError as exc:
        return failed(ctx, back, exc.key, **exc.params)
    return done(ctx, back, "message.deleted")


def _version_action(
    model: type[Routing] | type[Bom], doc_id: uuid.UUID, action: str, ctx: RequestContext
) -> Response:
    doc = service.get_version(ctx.db, ctx.audit, model, doc_id)
    material_id, version = doc.material_id, doc.version
    back = _material_url(material_id, doc)
    try:
        if action == "validate":
            service.validate(ctx.db, ctx.audit, doc)
        elif action == "obsolete":
            service.make_obsolete(ctx.db, ctx.audit, doc)
        elif action == "delete":
            service.delete_draft(ctx.db, ctx.audit, doc)
            back = _material_url(material_id)
        else:
            return failed(ctx, back, "error.not_found")
    except ServiceError as exc:
        return failed(ctx, back, exc.key, **exc.params)
    return done(ctx, back, f"routing.done.{action}", version=version)


# Registered last: "{action}" would otherwise catch "operations" and "lines".
@router.post("/routings/{routing_id}/{action}")
def routing_action(
    routing_id: uuid.UUID, action: str, ctx: RequestContext = Depends(can_manage)
) -> Response:
    return _version_action(Routing, routing_id, action, ctx)


@router.post("/boms/{bom_id}/{action}")
def bom_action(
    bom_id: uuid.UUID, action: str, ctx: RequestContext = Depends(can_manage)
) -> Response:
    return _version_action(Bom, bom_id, action, ctx)
