"""Plant hierarchy and shift calendars (US-ADM-02, EF-REF-01, EF-MOD-01).

Reading is open to every signed-in user (stations, lines and shifts appear everywhere);
changing the reference data is reserved to administrators in the MVP.
"""

import uuid
from collections.abc import Sequence
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from openmes.audit import service as audit
from openmes.audit.service import AuditContext
from openmes.core.errors import ConflictError, NotFoundError, ServiceError
from openmes.plant.models import (
    AVAILABLE_EXECUTION_MODELS,
    Area,
    Equipment,
    Level,
    PlantNode,
    Shift,
    WorkCenter,
    WorkUnit,
)
from openmes.plant.schemas import NodeCreate, NodeUpdate, ShiftData, SiteUpdate
from openmes.users.models import Site
from openmes.users.permissions import Permission
from openmes.users.service import require

# Level -> (model, parent model, name of the foreign key to the parent)
_LEVELS: dict[Level, tuple[type[PlantNode], type[PlantNode] | None, str | None]] = {
    Level.AREA: (Area, None, None),
    Level.WORK_CENTER: (WorkCenter, Area, "area_id"),
    Level.WORK_UNIT: (WorkUnit, WorkCenter, "work_center_id"),
    Level.EQUIPMENT: (Equipment, WorkUnit, "work_unit_id"),
}


def _site_id(ctx: AuditContext) -> uuid.UUID:
    if ctx.site_id is None:
        raise ServiceError("error.site_required")
    return ctx.site_id


# --- Site -----------------------------------------------------------------------------


def get_site(session: Session, ctx: AuditContext) -> Site:
    require(ctx, Permission.VIEW_QUEUE)
    site = session.get(Site, _site_id(ctx))
    if site is None:
        raise NotFoundError("error.not_found")
    return site


def check_timezone(name: str) -> str:
    name = name.strip()
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ServiceError("plant.timezone_invalid", timezone=name) from exc
    return name


def update_site(session: Session, ctx: AuditContext, data: SiteUpdate) -> Site:
    require(ctx, Permission.MANAGE_MASTER_DATA)
    site = get_site(session, ctx)
    before = _site_snapshot(site)
    site.name = data.name.strip()
    site.timezone = check_timezone(data.timezone)
    site.default_language = data.default_language.strip()
    old, new = audit.changed_fields(before, _site_snapshot(site))
    if new:
        audit.record(
            session,
            ctx,
            entity_type="site",
            entity_id=site.id,
            action="update",
            before=old,
            after=new,
        )
    return site


def _site_snapshot(site: Site) -> dict[str, Any]:
    return {
        "code": site.code,
        "name": site.name,
        "timezone": site.timezone,
        "default_language": site.default_language,
    }


# --- Hierarchy ------------------------------------------------------------------------


def get_tree(session: Session, ctx: AuditContext) -> Sequence[Area]:
    """Every area of the site with its lines, stations and equipment (archived included)."""
    require(ctx, Permission.VIEW_QUEUE)
    stmt = (
        select(Area)
        .where(Area.site_id == ctx.site_id)
        .order_by(Area.sort_order, Area.code)
        .options(
            selectinload(Area.work_centers)
            .selectinload(WorkCenter.work_units)
            .selectinload(WorkUnit.equipment)
        )
    )
    return session.scalars(stmt).all()


def list_work_units(
    session: Session, ctx: AuditContext, usable_only: bool = False
) -> list[WorkUnit]:
    require(ctx, Permission.VIEW_QUEUE)
    stmt = (
        select(WorkUnit)
        .join(WorkUnit.work_center)
        .join(WorkCenter.area)
        .where(WorkUnit.site_id == ctx.site_id)
        .order_by(Area.sort_order, Area.code, WorkCenter.sort_order, WorkCenter.code)
        .order_by(WorkUnit.sort_order, WorkUnit.code)
    )
    units = list(session.scalars(stmt).all())
    return [u for u in units if u.is_usable] if usable_only else units


def get_node(session: Session, ctx: AuditContext, level: Level, node_id: uuid.UUID) -> PlantNode:
    require(ctx, Permission.VIEW_QUEUE)
    model = _LEVELS[level][0]
    node = session.get(model, node_id)
    if node is None or node.site_id != ctx.site_id:
        raise NotFoundError("error.not_found")
    return node


def _parent_of(node: PlantNode, level: Level) -> PlantNode | None:
    fk = _LEVELS[level][2]
    if fk is None:
        return None
    parent_model = _LEVELS[level][1]
    assert parent_model is not None  # noqa: S101
    session = Session.object_session(node)
    assert session is not None  # noqa: S101
    return session.get(parent_model, getattr(node, fk))


def _check_code_free(
    session: Session,
    ctx: AuditContext,
    level: Level,
    parent_id: uuid.UUID | None,
    code: str,
    exclude: uuid.UUID | None = None,
) -> None:
    model, _parent_model, fk = _LEVELS[level]
    stmt = select(model.id).where(model.site_id == ctx.site_id, model.code == code)
    if fk is not None:
        stmt = stmt.where(getattr(model, fk) == parent_id)
    if exclude is not None:
        stmt = stmt.where(model.id != exclude)
    if session.scalar(stmt):
        raise ConflictError("plant.code_taken", code=code)


def _check_execution_model(data: NodeCreate | NodeUpdate) -> None:
    if data.execution_model not in AVAILABLE_EXECUTION_MODELS:
        raise ServiceError("plant.execution_model_unavailable")


def create_node(session: Session, ctx: AuditContext, data: NodeCreate) -> PlantNode:
    require(ctx, Permission.MANAGE_MASTER_DATA)
    site_id = _site_id(ctx)
    model, parent_model, fk = _LEVELS[data.level]
    code = data.code.strip()
    fields: dict[str, Any] = {
        "site_id": site_id,
        "code": code,
        "name": data.name.strip(),
        "sort_order": data.sort_order,
    }
    if parent_model is not None:
        assert fk is not None and data.parent_id is not None  # noqa: S101 - schema
        parent = session.get(parent_model, data.parent_id)
        if parent is None or parent.site_id != site_id:
            raise NotFoundError("error.not_found")
        if parent.is_archived:
            raise ConflictError("plant.parent_archived")
        fields[fk] = parent.id
    if data.level is Level.WORK_CENTER:
        _check_execution_model(data)
        fields["execution_model"] = data.execution_model.value
    if data.level is Level.EQUIPMENT:
        fields["equipment_class"] = data.equipment_class.strip()
    _check_code_free(session, ctx, data.level, data.parent_id, code)
    node = model(**fields)
    session.add(node)
    session.flush()
    audit.record(
        session,
        ctx,
        entity_type=data.level.value,
        entity_id=node.id,
        action="create",
        after=node.audit_snapshot(),
    )
    return node


def update_node(
    session: Session, ctx: AuditContext, level: Level, node_id: uuid.UUID, data: NodeUpdate
) -> PlantNode:
    require(ctx, Permission.MANAGE_MASTER_DATA)
    node = get_node(session, ctx, level, node_id)
    before = node.audit_snapshot()
    code = data.code.strip()
    fk = _LEVELS[level][2]
    _check_code_free(session, ctx, level, getattr(node, fk) if fk else None, code, exclude=node.id)
    node.code = code
    node.name = data.name.strip()
    node.sort_order = data.sort_order
    if isinstance(node, WorkCenter):
        _check_execution_model(data)
        node.execution_model = data.execution_model.value
    if isinstance(node, Equipment):
        node.equipment_class = data.equipment_class.strip()
    old, new = audit.changed_fields(before, node.audit_snapshot())
    if new:
        audit.record(
            session,
            ctx,
            entity_type=level.value,
            entity_id=node.id,
            action="update",
            before=old,
            after=new,
        )
    return node


def set_archived(
    session: Session, ctx: AuditContext, level: Level, node_id: uuid.UUID, archived: bool
) -> PlantNode:
    """Archive (hide from new use) or restore an element. Nothing is ever deleted."""
    require(ctx, Permission.MANAGE_MASTER_DATA)
    node = get_node(session, ctx, level, node_id)
    if node.is_archived == archived:
        return node
    if archived:
        children: list[PlantNode] = list(node.children)  # type: ignore[attr-defined]
        if any(not child.is_archived for child in children):
            raise ConflictError("plant.has_active_children")
        if isinstance(node, WorkUnit):
            from openmes.materials.service import work_unit_in_validated_routing

            if work_unit_in_validated_routing(session, node.id):
                raise ConflictError("plant.used_by_routing")
    else:
        parent = _parent_of(node, level)
        if parent is not None and parent.is_archived:
            raise ConflictError("plant.parent_archived")
    node.is_archived = archived
    audit.record(
        session,
        ctx,
        entity_type=level.value,
        entity_id=node.id,
        action="archive" if archived else "restore",
        before={"is_archived": not archived},
        after={"is_archived": archived},
    )
    return node


# --- Shifts ---------------------------------------------------------------------------


def list_shifts(
    session: Session, ctx: AuditContext, include_archived: bool = True
) -> Sequence[Shift]:
    require(ctx, Permission.VIEW_QUEUE)
    stmt = select(Shift).where(Shift.site_id == ctx.site_id).order_by(Shift.start_time, Shift.code)
    if not include_archived:
        stmt = stmt.where(Shift.is_archived.is_(False))
    return session.scalars(stmt).all()


def get_shift(session: Session, ctx: AuditContext, shift_id: uuid.UUID) -> Shift:
    require(ctx, Permission.VIEW_QUEUE)
    shift = session.get(Shift, shift_id)
    if shift is None or shift.site_id != ctx.site_id:
        raise NotFoundError("error.not_found")
    return shift


def _check_shift(
    session: Session, ctx: AuditContext, data: ShiftData, exclude: uuid.UUID | None
) -> None:
    stmt = select(Shift.id).where(Shift.site_id == ctx.site_id, Shift.code == data.code.strip())
    if exclude is not None:
        stmt = stmt.where(Shift.id != exclude)
    if session.scalar(stmt):
        raise ConflictError("plant.code_taken", code=data.code.strip())
    if data.start_time == data.end_time:
        raise ServiceError("shift.empty")


def _apply_shift(shift: Shift, data: ShiftData) -> None:
    shift.code = data.code.strip()
    shift.name = data.name.strip()
    shift.start_time = data.start_time.replace(second=0, microsecond=0)
    shift.end_time = data.end_time.replace(second=0, microsecond=0)
    shift.weekdays = data.weekdays
    shift.break_minutes = data.break_minutes
    if shift.break_minutes >= shift.duration_minutes:
        raise ServiceError("shift.break_too_long")


def create_shift(session: Session, ctx: AuditContext, data: ShiftData) -> Shift:
    require(ctx, Permission.MANAGE_MASTER_DATA)
    _check_shift(session, ctx, data, None)
    shift = Shift(site_id=_site_id(ctx))
    _apply_shift(shift, data)
    session.add(shift)
    session.flush()
    audit.record(
        session,
        ctx,
        entity_type="shift",
        entity_id=shift.id,
        action="create",
        after=shift.audit_snapshot(),
    )
    return shift


def update_shift(
    session: Session, ctx: AuditContext, shift_id: uuid.UUID, data: ShiftData
) -> Shift:
    require(ctx, Permission.MANAGE_MASTER_DATA)
    shift = get_shift(session, ctx, shift_id)
    _check_shift(session, ctx, data, shift.id)
    before = shift.audit_snapshot()
    _apply_shift(shift, data)
    old, new = audit.changed_fields(before, shift.audit_snapshot())
    if new:
        audit.record(
            session,
            ctx,
            entity_type="shift",
            entity_id=shift.id,
            action="update",
            before=old,
            after=new,
        )
    return shift


def set_shift_archived(
    session: Session, ctx: AuditContext, shift_id: uuid.UUID, archived: bool
) -> Shift:
    require(ctx, Permission.MANAGE_MASTER_DATA)
    shift = get_shift(session, ctx, shift_id)
    if shift.is_archived != archived:
        shift.is_archived = archived
        audit.record(
            session,
            ctx,
            entity_type="shift",
            entity_id=shift.id,
            action="archive" if archived else "restore",
            before={"is_archived": not archived},
            after={"is_archived": archived},
        )
    return shift
