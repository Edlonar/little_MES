"""Materials, and their versioned routings and bills of materials (US-ADM-03, EF-REF-03/04)."""

import uuid
from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from openmes.audit import service as audit
from openmes.audit.service import AuditContext
from openmes.core.db import utcnow
from openmes.core.errors import ConflictError, NotFoundError, ServiceError
from openmes.materials.models import (
    BomLine,
    MaterialDefinition,
    Routing,
    RoutingOperation,
    RoutingStatus,
)
from openmes.materials.schemas import BomLineData, MaterialCreate, MaterialUpdate, OperationData
from openmes.plant.models import WorkUnit
from openmes.users.permissions import Permission
from openmes.users.service import require

ENTITY = "material"
ROUTING = "routing"


# --- Materials ------------------------------------------------------------------------


def list_materials(
    session: Session, ctx: AuditContext, active_only: bool = False, search: str | None = None
) -> Sequence[MaterialDefinition]:
    require(ctx, Permission.VIEW_QUEUE)
    stmt = (
        select(MaterialDefinition)
        .where(MaterialDefinition.site_id == ctx.site_id)
        .order_by(MaterialDefinition.code)
    )
    if active_only:
        stmt = stmt.where(MaterialDefinition.is_active.is_(True))
    if search:
        pattern = f"%{search.strip().lower()}%"
        stmt = stmt.where(
            func.lower(MaterialDefinition.code).like(pattern)
            | func.lower(MaterialDefinition.name).like(pattern)
        )
    return session.scalars(stmt).all()


def get_material(session: Session, ctx: AuditContext, material_id: uuid.UUID) -> MaterialDefinition:
    require(ctx, Permission.VIEW_QUEUE)
    material = session.get(MaterialDefinition, material_id)
    if material is None or material.site_id != ctx.site_id:
        raise NotFoundError("error.not_found")
    return material


def find_material(session: Session, ctx: AuditContext, code: str) -> MaterialDefinition | None:
    require(ctx, Permission.VIEW_QUEUE)
    return session.scalar(
        select(MaterialDefinition).where(
            MaterialDefinition.site_id == ctx.site_id, MaterialDefinition.code == code.strip()
        )
    )


def create_material(
    session: Session, ctx: AuditContext, data: MaterialCreate
) -> MaterialDefinition:
    require(ctx, Permission.MANAGE_MASTER_DATA)
    code = data.code.strip()
    if find_material(session, ctx, code) is not None:
        raise ConflictError("material.code_taken", code=code)
    assert ctx.site_id is not None  # noqa: S101 - guaranteed by require()
    material = MaterialDefinition(
        site_id=ctx.site_id,
        code=code,
        name=data.name.strip(),
        unit=data.unit.strip(),
        material_type=data.material_type.value,
        tracking=data.tracking.value,
    )
    session.add(material)
    session.flush()
    audit.record(
        session,
        ctx,
        entity_type=ENTITY,
        entity_id=material.id,
        action="create",
        after=material.audit_snapshot(),
    )
    return material


def update_material(
    session: Session, ctx: AuditContext, material: MaterialDefinition, data: MaterialUpdate
) -> MaterialDefinition:
    require(ctx, Permission.MANAGE_MASTER_DATA)
    before = material.audit_snapshot()
    material.name = data.name.strip()
    material.unit = data.unit.strip()
    material.material_type = data.material_type.value
    material.tracking = data.tracking.value
    old, new = audit.changed_fields(before, material.audit_snapshot())
    if new:
        audit.record(
            session,
            ctx,
            entity_type=ENTITY,
            entity_id=material.id,
            action="update",
            before=old,
            after=new,
        )
    return material


def set_material_active(
    session: Session, ctx: AuditContext, material: MaterialDefinition, active: bool
) -> MaterialDefinition:
    """Archive or restore a material. Materials are never deleted (history, genealogy)."""
    require(ctx, Permission.MANAGE_MASTER_DATA)
    if material.is_active != active:
        material.is_active = active
        audit.record(
            session,
            ctx,
            entity_type=ENTITY,
            entity_id=material.id,
            action="restore" if active else "archive",
            before={"is_active": not active},
            after={"is_active": active},
        )
    return material


# --- Routings: reading ----------------------------------------------------------------


def list_routings(
    session: Session, ctx: AuditContext, material: MaterialDefinition
) -> Sequence[Routing]:
    require(ctx, Permission.VIEW_QUEUE)
    return session.scalars(
        select(Routing).where(Routing.material_id == material.id).order_by(Routing.version.desc())
    ).all()


def get_routing(session: Session, ctx: AuditContext, routing_id: uuid.UUID) -> Routing:
    require(ctx, Permission.VIEW_QUEUE)
    routing = session.get(Routing, routing_id)
    if routing is None or routing.site_id != ctx.site_id:
        raise NotFoundError("error.not_found")
    return routing


def validated_routing(session: Session, material_id: uuid.UUID) -> Routing | None:
    """The version to use when releasing a work order, if any (US-OF-02)."""
    return session.scalar(
        select(Routing).where(
            Routing.material_id == material_id,
            Routing.status == RoutingStatus.VALIDATED.value,
        )
    )


def work_unit_in_validated_routing(session: Session, work_unit_id: uuid.UUID) -> bool:
    return (
        session.scalar(
            select(RoutingOperation.id)
            .join(RoutingOperation.routing)
            .where(
                RoutingOperation.work_unit_id == work_unit_id,
                Routing.status == RoutingStatus.VALIDATED.value,
            )
            .limit(1)
        )
        is not None
    )


# --- Routings: versions ---------------------------------------------------------------


def _draft(routing: Routing) -> Routing:
    if not routing.is_editable:
        raise ConflictError("routing.not_draft")
    return routing


def create_version(session: Session, ctx: AuditContext, material: MaterialDefinition) -> Routing:
    """Start a new draft version, copied from the validated one (or the latest one)."""
    require(ctx, Permission.MANAGE_MASTER_DATA)
    versions = list_routings(session, ctx, material)
    if any(r.status == RoutingStatus.DRAFT.value for r in versions):
        raise ConflictError("routing.draft_exists")
    if not material.is_active:
        raise ConflictError("material.archived")
    source = next((r for r in versions if r.status == RoutingStatus.VALIDATED.value), None)
    source = source or (versions[0] if versions else None)
    draft = Routing(
        site_id=material.site_id,
        material_id=material.id,
        material=material,
        version=(versions[0].version + 1) if versions else 1,
    )
    session.add(draft)
    if source is not None:
        copies: dict[uuid.UUID, RoutingOperation] = {}
        for op in source.operations:
            copy = RoutingOperation(
                sequence=op.sequence,
                name=op.name,
                work_unit_id=op.work_unit_id,
                standard_time=op.standard_time,
                setup_time=op.setup_time,
                parameters=[dict(p) for p in op.parameters],
                instructions=op.instructions,
            )
            draft.operations.append(copy)
            copies[op.id] = copy
        for line in source.bom_lines:
            draft.bom_lines.append(
                BomLine(
                    position=line.position,
                    component_id=line.component_id,
                    quantity=line.quantity,
                    operation=copies.get(line.operation_id) if line.operation_id else None,
                )
            )
    session.flush()
    session.refresh(draft)
    audit.record(
        session,
        ctx,
        entity_type=ROUTING,
        entity_id=draft.id,
        action="create",
        after={**draft.audit_snapshot(), "copied_from": source.version if source else None},
    )
    return draft


def _would_cycle(session: Session, parent_id: uuid.UUID, component_id: uuid.UUID) -> bool:
    """True if ``parent`` appears in the validated BOM tree of ``component``."""
    seen: set[uuid.UUID] = set()
    stack = [component_id]
    while stack:
        current = stack.pop()
        if current == parent_id:
            return True
        if current in seen:
            continue
        seen.add(current)
        stack.extend(
            session.scalars(
                select(BomLine.component_id)
                .join(BomLine.routing)
                .where(
                    Routing.material_id == current,
                    Routing.status == RoutingStatus.VALIDATED.value,
                )
            ).all()
        )
    return False


def validation_errors(session: Session, routing: Routing) -> list[str]:
    """Translation keys of everything that prevents validating this version."""
    errors: list[str] = []
    if not routing.operations:
        errors.append("routing.no_operation")
    if any(not op.work_unit.is_usable for op in routing.operations):
        errors.append("routing.work_unit_archived")
    if any(not line.component.is_active for line in routing.bom_lines):
        errors.append("routing.component_archived")
    if any(
        _would_cycle(session, routing.material_id, line.component_id) for line in routing.bom_lines
    ):
        errors.append("routing.bom_cycle")
    return errors


def validate(session: Session, ctx: AuditContext, routing: Routing) -> Routing:
    require(ctx, Permission.MANAGE_MASTER_DATA)
    _draft(routing)
    errors = validation_errors(session, routing)
    if errors:
        raise ServiceError(errors[0])
    previous = validated_routing(session, routing.material_id)
    if previous is not None:
        previous.status = RoutingStatus.OBSOLETE.value
        audit.record(
            session,
            ctx,
            entity_type=ROUTING,
            entity_id=previous.id,
            action="status_change",
            before={"status": RoutingStatus.VALIDATED.value},
            after={"status": RoutingStatus.OBSOLETE.value, "replaced_by": routing.version},
        )
        session.flush()
    routing.status = RoutingStatus.VALIDATED.value
    routing.validated_at = utcnow()
    routing.validated_by_id = ctx.user.id if ctx.user else None
    audit.record(
        session,
        ctx,
        entity_type=ROUTING,
        entity_id=routing.id,
        action="status_change",
        before={"status": RoutingStatus.DRAFT.value},
        after={"status": routing.status, **routing.audit_snapshot()},
    )
    return routing


def make_obsolete(session: Session, ctx: AuditContext, routing: Routing) -> Routing:
    """Withdraw the validated version: no new work order can be released on it."""
    require(ctx, Permission.MANAGE_MASTER_DATA)
    if routing.status != RoutingStatus.VALIDATED.value:
        raise ConflictError("routing.not_validated")
    routing.status = RoutingStatus.OBSOLETE.value
    audit.record(
        session,
        ctx,
        entity_type=ROUTING,
        entity_id=routing.id,
        action="status_change",
        before={"status": RoutingStatus.VALIDATED.value},
        after={"status": routing.status},
    )
    return routing


def delete_draft(session: Session, ctx: AuditContext, routing: Routing) -> None:
    """A draft has never been used, so it can be thrown away."""
    require(ctx, Permission.MANAGE_MASTER_DATA)
    _draft(routing)
    snapshot = routing.audit_snapshot()
    audit.record(
        session, ctx, entity_type=ROUTING, entity_id=routing.id, action="delete", before=snapshot
    )
    session.delete(routing)
    session.flush()


# --- Routings: editing a draft --------------------------------------------------------


def _check_work_unit(session: Session, ctx: AuditContext, work_unit_id: uuid.UUID) -> WorkUnit:
    unit = session.get(WorkUnit, work_unit_id)
    if unit is None or unit.site_id != ctx.site_id:
        raise ServiceError("routing.work_unit_invalid")
    if not unit.is_usable:
        raise ServiceError("routing.work_unit_archived")
    return unit


def _record_change(
    session: Session,
    ctx: AuditContext,
    routing: Routing,
    action: str,
    before: dict[str, object] | None = None,
    after: dict[str, object] | None = None,
) -> None:
    audit.record(
        session,
        ctx,
        entity_type=ROUTING,
        entity_id=routing.id,
        action=action,
        before={"version": routing.version, **before} if before else None,
        after={"version": routing.version, **after} if after else None,
    )


def _sequence_taken(routing: Routing, sequence: int, exclude: RoutingOperation | None) -> bool:
    return any(op.sequence == sequence and op is not exclude for op in routing.operations)


def add_operation(
    session: Session, ctx: AuditContext, routing: Routing, data: OperationData
) -> RoutingOperation:
    require(ctx, Permission.MANAGE_MASTER_DATA)
    _draft(routing)
    if _sequence_taken(routing, data.sequence, None):
        raise ConflictError("routing.sequence_taken", sequence=data.sequence)
    unit = _check_work_unit(session, ctx, data.work_unit_id)
    op = RoutingOperation(
        sequence=data.sequence,
        name=data.name.strip(),
        work_unit_id=unit.id,
        work_unit=unit,
        standard_time=data.standard_time,
        setup_time=data.setup_time,
        parameters=[p.model_dump() for p in data.parameters],
        instructions=data.instructions.strip(),
    )
    routing.operations.append(op)
    routing.operations.sort(key=lambda o: o.sequence)
    session.flush()
    _record_change(session, ctx, routing, "operation_add", after={"operation": op.summary()})
    return op


def _get_operation(routing: Routing, operation_id: uuid.UUID) -> RoutingOperation:
    for op in routing.operations:
        if op.id == operation_id:
            return op
    raise NotFoundError("error.not_found")


def update_operation(
    session: Session,
    ctx: AuditContext,
    routing: Routing,
    operation_id: uuid.UUID,
    data: OperationData,
) -> RoutingOperation:
    require(ctx, Permission.MANAGE_MASTER_DATA)
    _draft(routing)
    op = _get_operation(routing, operation_id)
    if _sequence_taken(routing, data.sequence, op):
        raise ConflictError("routing.sequence_taken", sequence=data.sequence)
    unit = _check_work_unit(session, ctx, data.work_unit_id)
    before = op.summary()
    op.sequence = data.sequence
    op.name = data.name.strip()
    op.work_unit_id = unit.id
    op.work_unit = unit
    op.standard_time = data.standard_time
    op.setup_time = data.setup_time
    op.parameters = [p.model_dump() for p in data.parameters]
    op.instructions = data.instructions.strip()
    routing.operations.sort(key=lambda o: o.sequence)
    session.flush()
    _record_change(
        session,
        ctx,
        routing,
        "operation_update",
        before={"operation": before},
        after={"operation": op.summary()},
    )
    return op


def remove_operation(
    session: Session, ctx: AuditContext, routing: Routing, operation_id: uuid.UUID
) -> None:
    require(ctx, Permission.MANAGE_MASTER_DATA)
    _draft(routing)
    op = _get_operation(routing, operation_id)
    for line in routing.bom_lines:
        if line.operation_id == op.id:
            line.operation = None
    _record_change(session, ctx, routing, "operation_remove", before={"operation": op.summary()})
    routing.operations.remove(op)
    session.flush()


def add_bom_line(
    session: Session, ctx: AuditContext, routing: Routing, data: BomLineData
) -> BomLine:
    require(ctx, Permission.MANAGE_MASTER_DATA)
    _draft(routing)
    component = session.get(MaterialDefinition, data.component_id)
    if component is None or component.site_id != ctx.site_id or not component.is_active:
        raise ServiceError("routing.component_invalid")
    if component.id == routing.material_id:
        raise ServiceError("routing.bom_self")
    if any(line.component_id == component.id for line in routing.bom_lines):
        raise ConflictError("routing.component_taken", code=component.code)
    if _would_cycle(session, routing.material_id, component.id):
        raise ServiceError("routing.bom_cycle")
    operation = None
    if data.operation_sequence is not None:
        operation = next(
            (op for op in routing.operations if op.sequence == data.operation_sequence), None
        )
        if operation is None:
            raise ServiceError("routing.operation_unknown", sequence=data.operation_sequence)
    line = BomLine(
        position=max((ln.position for ln in routing.bom_lines), default=0) + 1,
        component_id=component.id,
        component=component,
        quantity=data.quantity,
        operation=operation,
    )
    routing.bom_lines.append(line)
    session.flush()
    _record_change(session, ctx, routing, "bom_add", after={"bom_line": line.summary()})
    return line


def remove_bom_line(
    session: Session, ctx: AuditContext, routing: Routing, line_id: uuid.UUID
) -> None:
    require(ctx, Permission.MANAGE_MASTER_DATA)
    _draft(routing)
    line = next((ln for ln in routing.bom_lines if ln.id == line_id), None)
    if line is None:
        raise NotFoundError("error.not_found")
    _record_change(session, ctx, routing, "bom_remove", before={"bom_line": line.summary()})
    routing.bom_lines.remove(line)
    session.flush()
