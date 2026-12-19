"""Plant hierarchy and shifts, JSON API."""

import uuid

from fastapi import APIRouter, Depends

from openmes.plant import service
from openmes.plant.models import Level
from openmes.plant.schemas import (
    AreaRead,
    NodeCreate,
    NodeRead,
    NodeUpdate,
    PlantRead,
    ShiftData,
    ShiftRead,
    SiteRead,
    SiteUpdate,
)
from openmes.web.context import RequestContext, get_context, verify_csrf

router = APIRouter(tags=["plant"], dependencies=[Depends(verify_csrf)])


@router.get("/plant", response_model=PlantRead)
def get_plant(ctx: RequestContext = Depends(get_context)) -> PlantRead:
    """The site and its whole hierarchy: areas > lines > stations > equipment."""
    return PlantRead(
        site=SiteRead.model_validate(service.get_site(ctx.db, ctx.audit)),
        areas=[AreaRead.model_validate(a) for a in service.get_tree(ctx.db, ctx.audit)],
    )


@router.patch("/plant/site", response_model=SiteRead)
def update_site(data: SiteUpdate, ctx: RequestContext = Depends(get_context)) -> SiteRead:
    site = service.update_site(ctx.db, ctx.audit, data)
    ctx.db.commit()
    return SiteRead.model_validate(site)


@router.post("/plant/nodes", response_model=NodeRead, status_code=201)
def create_node(data: NodeCreate, ctx: RequestContext = Depends(get_context)) -> NodeRead:
    node = service.create_node(ctx.db, ctx.audit, data)
    ctx.db.commit()
    return NodeRead.model_validate(node)


@router.put("/plant/{level}/{node_id}", response_model=NodeRead)
def update_node(
    level: Level, node_id: uuid.UUID, data: NodeUpdate, ctx: RequestContext = Depends(get_context)
) -> NodeRead:
    node = service.update_node(ctx.db, ctx.audit, level, node_id, data)
    ctx.db.commit()
    return NodeRead.model_validate(node)


@router.post("/plant/{level}/{node_id}/archive", response_model=NodeRead)
def archive_node(
    level: Level, node_id: uuid.UUID, ctx: RequestContext = Depends(get_context)
) -> NodeRead:
    node = service.set_archived(ctx.db, ctx.audit, level, node_id, True)
    ctx.db.commit()
    return NodeRead.model_validate(node)


@router.post("/plant/{level}/{node_id}/restore", response_model=NodeRead)
def restore_node(
    level: Level, node_id: uuid.UUID, ctx: RequestContext = Depends(get_context)
) -> NodeRead:
    node = service.set_archived(ctx.db, ctx.audit, level, node_id, False)
    ctx.db.commit()
    return NodeRead.model_validate(node)


@router.get("/shifts", response_model=list[ShiftRead], tags=["shifts"])
def list_shifts(ctx: RequestContext = Depends(get_context)) -> list[ShiftRead]:
    return [ShiftRead.model_validate(s) for s in service.list_shifts(ctx.db, ctx.audit)]


@router.post("/shifts", response_model=ShiftRead, status_code=201, tags=["shifts"])
def create_shift(data: ShiftData, ctx: RequestContext = Depends(get_context)) -> ShiftRead:
    shift = service.create_shift(ctx.db, ctx.audit, data)
    ctx.db.commit()
    return ShiftRead.model_validate(shift)


@router.put("/shifts/{shift_id}", response_model=ShiftRead, tags=["shifts"])
def update_shift(
    shift_id: uuid.UUID, data: ShiftData, ctx: RequestContext = Depends(get_context)
) -> ShiftRead:
    shift = service.update_shift(ctx.db, ctx.audit, shift_id, data)
    ctx.db.commit()
    return ShiftRead.model_validate(shift)
