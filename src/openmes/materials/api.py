"""Materials, routings and BOMs, JSON API."""

import uuid

from fastapi import APIRouter, Depends, Response

from openmes.materials import service
from openmes.materials.models import Bom, Routing
from openmes.materials.schemas import (
    BomLineData,
    BomRead,
    MaterialCreate,
    MaterialRead,
    MaterialUpdate,
    OperationData,
    RoutingRead,
)
from openmes.web.context import RequestContext, get_context, verify_csrf

router = APIRouter(tags=["materials"], dependencies=[Depends(verify_csrf)])


@router.get("/materials", response_model=list[MaterialRead])
def list_materials(
    q: str | None = None, ctx: RequestContext = Depends(get_context)
) -> list[MaterialRead]:
    return [
        MaterialRead.model_validate(m) for m in service.list_materials(ctx.db, ctx.audit, search=q)
    ]


@router.post("/materials", response_model=MaterialRead, status_code=201)
def create_material(
    data: MaterialCreate, ctx: RequestContext = Depends(get_context)
) -> MaterialRead:
    material = service.create_material(ctx.db, ctx.audit, data)
    ctx.db.commit()
    return MaterialRead.model_validate(material)


@router.get("/materials/{material_id}", response_model=MaterialRead)
def get_material(
    material_id: uuid.UUID, ctx: RequestContext = Depends(get_context)
) -> MaterialRead:
    return MaterialRead.model_validate(service.get_material(ctx.db, ctx.audit, material_id))


@router.put("/materials/{material_id}", response_model=MaterialRead)
def update_material(
    material_id: uuid.UUID, data: MaterialUpdate, ctx: RequestContext = Depends(get_context)
) -> MaterialRead:
    material = service.get_material(ctx.db, ctx.audit, material_id)
    service.update_material(ctx.db, ctx.audit, material, data)
    ctx.db.commit()
    return MaterialRead.model_validate(material)


@router.get("/materials/{material_id}/routings", response_model=list[RoutingRead])
def list_routings(
    material_id: uuid.UUID, ctx: RequestContext = Depends(get_context)
) -> list[RoutingRead]:
    material = service.get_material(ctx.db, ctx.audit, material_id)
    return [
        RoutingRead.model_validate(r) for r in service.list_routings(ctx.db, ctx.audit, material)
    ]


@router.post("/materials/{material_id}/routings", response_model=RoutingRead, status_code=201)
def create_version(
    material_id: uuid.UUID, ctx: RequestContext = Depends(get_context)
) -> RoutingRead:
    """New draft version, copied from the validated (or latest) one."""
    material = service.get_material(ctx.db, ctx.audit, material_id)
    draft = service.create_version(ctx.db, ctx.audit, Routing, material)
    ctx.db.commit()
    return RoutingRead.model_validate(draft)


@router.get("/routings/{routing_id}", response_model=RoutingRead, tags=["routings"])
def get_routing(routing_id: uuid.UUID, ctx: RequestContext = Depends(get_context)) -> RoutingRead:
    return RoutingRead.model_validate(service.get_routing(ctx.db, ctx.audit, routing_id))


@router.post(
    "/routings/{routing_id}/operations",
    response_model=RoutingRead,
    status_code=201,
    tags=["routings"],
)
def add_operation(
    routing_id: uuid.UUID, data: OperationData, ctx: RequestContext = Depends(get_context)
) -> RoutingRead:
    routing = service.get_routing(ctx.db, ctx.audit, routing_id)
    service.add_operation(ctx.db, ctx.audit, routing, data)
    ctx.db.commit()
    return RoutingRead.model_validate(routing)


@router.put(
    "/routings/{routing_id}/operations/{operation_id}",
    response_model=RoutingRead,
    tags=["routings"],
)
def update_operation(
    routing_id: uuid.UUID,
    operation_id: uuid.UUID,
    data: OperationData,
    ctx: RequestContext = Depends(get_context),
) -> RoutingRead:
    routing = service.get_routing(ctx.db, ctx.audit, routing_id)
    service.update_operation(ctx.db, ctx.audit, routing, operation_id, data)
    ctx.db.commit()
    return RoutingRead.model_validate(routing)


@router.delete(
    "/routings/{routing_id}/operations/{operation_id}", status_code=204, tags=["routings"]
)
def remove_operation(
    routing_id: uuid.UUID, operation_id: uuid.UUID, ctx: RequestContext = Depends(get_context)
) -> Response:
    routing = service.get_routing(ctx.db, ctx.audit, routing_id)
    service.remove_operation(ctx.db, ctx.audit, routing, operation_id)
    ctx.db.commit()
    return Response(status_code=204)


@router.post("/routings/{routing_id}/validate", response_model=RoutingRead, tags=["routings"])
def validate(routing_id: uuid.UUID, ctx: RequestContext = Depends(get_context)) -> RoutingRead:
    routing = service.get_routing(ctx.db, ctx.audit, routing_id)
    service.validate(ctx.db, ctx.audit, routing)
    ctx.db.commit()
    return RoutingRead.model_validate(routing)


@router.post("/routings/{routing_id}/obsolete", response_model=RoutingRead, tags=["routings"])
def make_obsolete(routing_id: uuid.UUID, ctx: RequestContext = Depends(get_context)) -> RoutingRead:
    routing = service.get_routing(ctx.db, ctx.audit, routing_id)
    service.make_obsolete(ctx.db, ctx.audit, routing)
    ctx.db.commit()
    return RoutingRead.model_validate(routing)


@router.delete("/routings/{routing_id}", status_code=204, tags=["routings"])
def delete_draft(routing_id: uuid.UUID, ctx: RequestContext = Depends(get_context)) -> Response:
    routing = service.get_routing(ctx.db, ctx.audit, routing_id)
    service.delete_draft(ctx.db, ctx.audit, routing)
    ctx.db.commit()
    return Response(status_code=204)


@router.get("/materials/{material_id}/boms", response_model=list[BomRead], tags=["boms"])
def list_boms(material_id: uuid.UUID, ctx: RequestContext = Depends(get_context)) -> list[BomRead]:
    material = service.get_material(ctx.db, ctx.audit, material_id)
    return [BomRead.model_validate(b) for b in service.list_boms(ctx.db, ctx.audit, material)]


@router.post(
    "/materials/{material_id}/boms", response_model=BomRead, status_code=201, tags=["boms"]
)
def create_bom_version(
    material_id: uuid.UUID, ctx: RequestContext = Depends(get_context)
) -> BomRead:
    """New draft BOM version, copied from the validated (or latest) one."""
    material = service.get_material(ctx.db, ctx.audit, material_id)
    draft = service.create_version(ctx.db, ctx.audit, Bom, material)
    ctx.db.commit()
    return BomRead.model_validate(draft)


@router.get("/boms/{bom_id}", response_model=BomRead, tags=["boms"])
def get_bom(bom_id: uuid.UUID, ctx: RequestContext = Depends(get_context)) -> BomRead:
    return BomRead.model_validate(service.get_bom(ctx.db, ctx.audit, bom_id))


@router.post("/boms/{bom_id}/lines", response_model=BomRead, status_code=201, tags=["boms"])
def add_bom_line(
    bom_id: uuid.UUID, data: BomLineData, ctx: RequestContext = Depends(get_context)
) -> BomRead:
    bom = service.get_bom(ctx.db, ctx.audit, bom_id)
    service.add_bom_line(ctx.db, ctx.audit, bom, data)
    ctx.db.commit()
    return BomRead.model_validate(bom)


@router.delete("/boms/{bom_id}/lines/{line_id}", status_code=204, tags=["boms"])
def remove_bom_line(
    bom_id: uuid.UUID, line_id: uuid.UUID, ctx: RequestContext = Depends(get_context)
) -> Response:
    bom = service.get_bom(ctx.db, ctx.audit, bom_id)
    service.remove_bom_line(ctx.db, ctx.audit, bom, line_id)
    ctx.db.commit()
    return Response(status_code=204)


@router.post("/boms/{bom_id}/validate", response_model=BomRead, tags=["boms"])
def validate_bom(bom_id: uuid.UUID, ctx: RequestContext = Depends(get_context)) -> BomRead:
    bom = service.get_bom(ctx.db, ctx.audit, bom_id)
    service.validate(ctx.db, ctx.audit, bom)
    ctx.db.commit()
    return BomRead.model_validate(bom)


@router.post("/boms/{bom_id}/obsolete", response_model=BomRead, tags=["boms"])
def make_bom_obsolete(bom_id: uuid.UUID, ctx: RequestContext = Depends(get_context)) -> BomRead:
    bom = service.get_bom(ctx.db, ctx.audit, bom_id)
    service.make_obsolete(ctx.db, ctx.audit, bom)
    ctx.db.commit()
    return BomRead.model_validate(bom)


@router.delete("/boms/{bom_id}", status_code=204, tags=["boms"])
def delete_bom_draft(bom_id: uuid.UUID, ctx: RequestContext = Depends(get_context)) -> Response:
    bom = service.get_bom(ctx.db, ctx.audit, bom_id)
    service.delete_draft(ctx.db, ctx.audit, bom)
    ctx.db.commit()
    return Response(status_code=204)
