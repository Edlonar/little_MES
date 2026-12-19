"""Downtime and scrap reasons, JSON API."""

import uuid

from fastapi import APIRouter, Depends

from openmes.reasons import service
from openmes.reasons.models import Reason, ReasonKind
from openmes.reasons.schemas import (
    CategoryCreate,
    CategoryData,
    CategoryRead,
    ReasonData,
    ReasonRead,
)
from openmes.web.context import RequestContext, get_context, verify_csrf

router = APIRouter(tags=["reasons"], dependencies=[Depends(verify_csrf)])


def _reason(reason: Reason) -> ReasonRead:
    out = ReasonRead.model_validate(reason)
    out.work_unit_ids = [u.id for u in reason.work_units]
    return out


@router.get("/reasons", response_model=list[CategoryRead])
def list_reasons(
    kind: ReasonKind = ReasonKind.DOWNTIME,
    work_unit_id: uuid.UUID | None = None,
    ctx: RequestContext = Depends(get_context),
) -> list[CategoryRead]:
    """The reason tree. With ``work_unit_id``: only the active reasons offered on that station."""
    categories = service.list_tree(ctx.db, ctx.audit, kind, include_archived=work_unit_id is None)
    offered = None
    if work_unit_id is not None:
        offered = {
            r.id for r in service.reasons_for_work_unit(ctx.db, ctx.audit, kind, work_unit_id)
        }
    out = []
    for category in categories:
        item = CategoryRead.model_validate(category)
        item.reasons = [_reason(r) for r in category.reasons if offered is None or r.id in offered]
        if offered is None or item.reasons:
            out.append(item)
    return out


@router.post("/reason-categories", response_model=CategoryRead, status_code=201)
def create_category(
    data: CategoryCreate, ctx: RequestContext = Depends(get_context)
) -> CategoryRead:
    category = service.create_category(ctx.db, ctx.audit, data)
    ctx.db.commit()
    return CategoryRead.model_validate(category)


@router.put("/reason-categories/{category_id}", response_model=CategoryRead)
def update_category(
    category_id: uuid.UUID, data: CategoryData, ctx: RequestContext = Depends(get_context)
) -> CategoryRead:
    category = service.update_category(ctx.db, ctx.audit, category_id, data)
    ctx.db.commit()
    return CategoryRead.model_validate(category)


@router.post("/reasons", response_model=ReasonRead, status_code=201)
def create_reason(data: ReasonData, ctx: RequestContext = Depends(get_context)) -> ReasonRead:
    reason = service.create_reason(ctx.db, ctx.audit, data)
    ctx.db.commit()
    return _reason(reason)


@router.put("/reasons/{reason_id}", response_model=ReasonRead)
def update_reason(
    reason_id: uuid.UUID, data: ReasonData, ctx: RequestContext = Depends(get_context)
) -> ReasonRead:
    reason = service.update_reason(ctx.db, ctx.audit, reason_id, data)
    ctx.db.commit()
    return _reason(reason)


@router.post("/reasons/{reason_id}/archive", response_model=ReasonRead)
def archive_reason(reason_id: uuid.UUID, ctx: RequestContext = Depends(get_context)) -> ReasonRead:
    reason = service.set_reason_archived(ctx.db, ctx.audit, reason_id, True)
    ctx.db.commit()
    return _reason(reason)


@router.post("/reasons/{reason_id}/restore", response_model=ReasonRead)
def restore_reason(reason_id: uuid.UUID, ctx: RequestContext = Depends(get_context)) -> ReasonRead:
    reason = service.set_reason_archived(ctx.db, ctx.audit, reason_id, False)
    ctx.db.commit()
    return _reason(reason)
