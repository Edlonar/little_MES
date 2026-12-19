"""Materials, and their versioned routings and bills of materials (US-ADM-03, EF-REF-03/04).

Routings and BOMs are versioned separately: a material can have routing v3 and BOM v5.
"""

import uuid
from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from openmes.audit import service as audit
from openmes.audit.service import AuditContext
from openmes.core.db import utcnow
from openmes.core.errors import ConflictError, NotFoundError, ServiceError
from openmes.materials.models import (
    Bom,
    BomLine,
    DefinitionStatus,
    MaterialDefinition,
    Routing,
    RoutingOperation,
    VersionedDefinition,
)
from openmes.materials.schemas import BomLineData, MaterialCreate, MaterialUpdate, OperationData
from openmes.plant.models import WorkUnit
from openmes.users.permissions import Permission
from openmes.users.service import require

ENTITY = "material"
ROUTING = "routing"
BOM = "bom"

Definition = Routing | Bom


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


# --- Versions: reading ----------------------------------------------------------------


def _entity(doc: VersionedDefinition | type[VersionedDefinition]) -> str:
    cls = doc if isinstance(doc, type) else type(doc)
    return ROUTING if cls is Routing else BOM


def list_versions[D: VersionedDefinition](
    session: Session, ctx: AuditContext, model: type[D], material: MaterialDefinition
) -> Sequence[D]:
    """Every version of the material's routing (or BOM), newest first."""
    require(ctx, Permission.VIEW_QUEUE)
    return session.scalars(
        select(model).where(model.material_id == material.id).order_by(model.version.desc())
    ).all()


def list_routings(
    session: Session, ctx: AuditContext, material: MaterialDefinition
) -> Sequence[Routing]:
    return list_versions(session, ctx, Routing, material)


def list_boms(session: Session, ctx: AuditContext, material: MaterialDefinition) -> Sequence[Bom]:
    return list_versions(session, ctx, Bom, material)


def get_version[D: VersionedDefinition](
    session: Session, ctx: AuditContext, model: type[D], doc_id: uuid.UUID
) -> D:
    require(ctx, Permission.VIEW_QUEUE)
    doc = session.get(model, doc_id)
    if doc is None or doc.site_id != ctx.site_id:
        raise NotFoundError("error.not_found")
    return doc


def get_routing(session: Session, ctx: AuditContext, routing_id: uuid.UUID) -> Routing:
    return get_version(session, ctx, Routing, routing_id)


def get_bom(session: Session, ctx: AuditContext, bom_id: uuid.UUID) -> Bom:
    return get_version(session, ctx, Bom, bom_id)


def _validated[D: VersionedDefinition](
    session: Session, model: type[D], material_id: uuid.UUID
) -> D | None:
    return session.scalar(
        select(model).where(
            model.material_id == material_id, model.status == DefinitionStatus.VALIDATED.value
        )
    )


def validated_routing(session: Session, material_id: uuid.UUID) -> Routing | None:
    """The routing version to use when releasing a work order, if any (US-OF-02)."""
    return _validated(session, Routing, material_id)


def validated_bom(session: Session, material_id: uuid.UUID) -> Bom | None:
    return _validated(session, Bom, material_id)


def has_validated_routing(session: Session, material_id: uuid.UUID) -> bool:
    """Work orders can only be made for such materials (US-OF-01)."""
    return validated_routing(session, material_id) is not None


def materials_with_validated_routing(
    session: Session, ctx: AuditContext
) -> Sequence[MaterialDefinition]:
    require(ctx, Permission.VIEW_QUEUE)
    return session.scalars(
        select(MaterialDefinition)
        .join(Routing, Routing.material_id == MaterialDefinition.id)
        .where(
            MaterialDefinition.site_id == ctx.site_id,
            MaterialDefinition.is_active.is_(True),
            Routing.status == DefinitionStatus.VALIDATED.value,
        )
        .order_by(MaterialDefinition.code)
    ).all()


def work_unit_in_validated_routing(session: Session, work_unit_id: uuid.UUID) -> bool:
    return (
        session.scalar(
            select(RoutingOperation.id)
            .join(RoutingOperation.routing)
            .where(
                RoutingOperation.work_unit_id == work_unit_id,
                Routing.status == DefinitionStatus.VALIDATED.value,
            )
            .limit(1)
        )
        is not None
    )


# --- Versions: lifecycle --------------------------------------------------------------


def _draft[D: VersionedDefinition](doc: D) -> D:
    if not doc.is_editable:
        raise ConflictError("routing.not_draft")
    return doc


def _copy_into(source: VersionedDefinition, draft: VersionedDefinition) -> None:
    if isinstance(source, Routing) and isinstance(draft, Routing):
        for op in source.operations:
            draft.operations.append(
                RoutingOperation(
                    sequence=op.sequence,
                    name=op.name,
                    work_unit_id=op.work_unit_id,
                    standard_time=op.standard_time,
                    setup_time=op.setup_time,
                    parameters=[dict(p) for p in op.parameters],
                    instructions=op.instructions,
                )
            )
    elif isinstance(source, Bom) and isinstance(draft, Bom):
        for line in source.lines:
            draft.lines.append(
                BomLine(
                    position=line.position,
                    component_id=line.component_id,
                    quantity=line.quantity,
                    operation_sequence=line.operation_sequence,
                )
            )


def create_version[D: VersionedDefinition](
    session: Session, ctx: AuditContext, model: type[D], material: MaterialDefinition
) -> D:
    """Start a new draft, copied from the validated version (or the latest one)."""
    require(ctx, Permission.MANAGE_MASTER_DATA)
    versions = list_versions(session, ctx, model, material)
    if any(v.status == DefinitionStatus.DRAFT.value for v in versions):
        raise ConflictError("routing.draft_exists")
    if not material.is_active:
        raise ConflictError("material.archived")
    source = next((v for v in versions if v.status == DefinitionStatus.VALIDATED.value), None)
    source = source or (versions[0] if versions else None)
    draft = model()
    draft.site_id = material.site_id
    draft.material_id = material.id
    draft.version = (versions[0].version + 1) if versions else 1
    session.add(draft)
    if source is not None:
        _copy_into(source, draft)
    session.flush()
    session.refresh(draft)
    audit.record(
        session,
        ctx,
        entity_type=_entity(model),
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
                .join(BomLine.bom)
                .where(Bom.material_id == current, Bom.status == DefinitionStatus.VALIDATED.value)
            ).all()
        )
    return False


def validation_errors(session: Session, doc: VersionedDefinition) -> list[str]:
    """Translation keys of everything that prevents validating this version."""
    errors: list[str] = []
    if isinstance(doc, Routing):
        if not doc.operations:
            errors.append("routing.no_operation")
        if any(not op.work_unit.is_usable for op in doc.operations):
            errors.append("routing.work_unit_archived")
    elif isinstance(doc, Bom):
        if not doc.lines:
            errors.append("bom.no_line")
        if any(not line.component.is_active for line in doc.lines):
            errors.append("routing.component_archived")
        if any(_would_cycle(session, doc.material_id, line.component_id) for line in doc.lines):
            errors.append("routing.bom_cycle")
    return errors


def validate[D: VersionedDefinition](session: Session, ctx: AuditContext, doc: D) -> D:
    require(ctx, Permission.MANAGE_MASTER_DATA)
    _draft(doc)
    errors = validation_errors(session, doc)
    if errors:
        raise ServiceError(errors[0])
    entity = _entity(doc)
    previous = _validated(session, type(doc), doc.material_id)
    if previous is not None:
        previous.status = DefinitionStatus.OBSOLETE.value
        audit.record(
            session,
            ctx,
            entity_type=entity,
            entity_id=previous.id,
            action="status_change",
            before={"status": DefinitionStatus.VALIDATED.value},
            after={"status": DefinitionStatus.OBSOLETE.value, "replaced_by": doc.version},
        )
        session.flush()
    doc.status = DefinitionStatus.VALIDATED.value
    doc.validated_at = utcnow()
    doc.validated_by_id = ctx.user.id if ctx.user else None
    audit.record(
        session,
        ctx,
        entity_type=entity,
        entity_id=doc.id,
        action="status_change",
        before={"status": DefinitionStatus.DRAFT.value},
        after={**doc.audit_snapshot(), "status": doc.status},
    )
    return doc


def make_obsolete[D: VersionedDefinition](session: Session, ctx: AuditContext, doc: D) -> D:
    """Withdraw the validated version (for a routing: no new work order can use it)."""
    require(ctx, Permission.MANAGE_MASTER_DATA)
    if doc.status != DefinitionStatus.VALIDATED.value:
        raise ConflictError("routing.not_validated")
    doc.status = DefinitionStatus.OBSOLETE.value
    audit.record(
        session,
        ctx,
        entity_type=_entity(doc),
        entity_id=doc.id,
        action="status_change",
        before={"status": DefinitionStatus.VALIDATED.value},
        after={"status": doc.status},
    )
    return doc


def delete_draft(session: Session, ctx: AuditContext, doc: Definition) -> None:
    """A draft has never been used, so it can be thrown away."""
    require(ctx, Permission.MANAGE_MASTER_DATA)
    _draft(doc)
    audit.record(
        session,
        ctx,
        entity_type=_entity(doc),
        entity_id=doc.id,
        action="delete",
        before=doc.audit_snapshot(),
    )
    session.delete(doc)
    session.flush()


def _record_change(
    session: Session,
    ctx: AuditContext,
    doc: Definition,
    action: str,
    before: dict[str, object] | None = None,
    after: dict[str, object] | None = None,
) -> None:
    audit.record(
        session,
        ctx,
        entity_type=_entity(doc),
        entity_id=doc.id,
        action=action,
        before={"version": doc.version, **before} if before else None,
        after={"version": doc.version, **after} if after else None,
    )


# --- Routings: editing a draft --------------------------------------------------------


def _check_work_unit(session: Session, ctx: AuditContext, work_unit_id: uuid.UUID) -> WorkUnit:
    unit = session.get(WorkUnit, work_unit_id)
    if unit is None or unit.site_id != ctx.site_id:
        raise ServiceError("routing.work_unit_invalid")
    if not unit.is_usable:
        raise ServiceError("routing.work_unit_archived")
    return unit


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
    _record_change(session, ctx, routing, "operation_remove", before={"operation": op.summary()})
    routing.operations.remove(op)
    session.flush()


# --- BOMs: editing a draft ------------------------------------------------------------


def add_bom_line(session: Session, ctx: AuditContext, bom: Bom, data: BomLineData) -> BomLine:
    require(ctx, Permission.MANAGE_MASTER_DATA)
    _draft(bom)
    component = session.get(MaterialDefinition, data.component_id)
    if component is None or component.site_id != ctx.site_id or not component.is_active:
        raise ServiceError("routing.component_invalid")
    if component.id == bom.material_id:
        raise ServiceError("routing.bom_self")
    if any(line.component_id == component.id for line in bom.lines):
        raise ConflictError("routing.component_taken", code=component.code)
    if _would_cycle(session, bom.material_id, component.id):
        raise ServiceError("routing.bom_cycle")
    line = BomLine(
        position=max((ln.position for ln in bom.lines), default=0) + 1,
        component_id=component.id,
        component=component,
        quantity=data.quantity,
        operation_sequence=data.operation_sequence,
    )
    bom.lines.append(line)
    session.flush()
    _record_change(session, ctx, bom, "bom_add", after={"bom_line": line.summary()})
    return line


def remove_bom_line(session: Session, ctx: AuditContext, bom: Bom, line_id: uuid.UUID) -> None:
    require(ctx, Permission.MANAGE_MASTER_DATA)
    _draft(bom)
    line = next((ln for ln in bom.lines if ln.id == line_id), None)
    if line is None:
        raise NotFoundError("error.not_found")
    _record_change(session, ctx, bom, "bom_remove", before={"bom_line": line.summary()})
    bom.lines.remove(line)
    session.flush()
