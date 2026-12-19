import uuid
from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from openmes.audit import service as audit
from openmes.audit.service import AuditContext
from openmes.core.errors import ConflictError, NotFoundError
from openmes.materials.models import MaterialDefinition
from openmes.materials.schemas import MaterialCreate
from openmes.users.permissions import Permission
from openmes.users.service import require

ENTITY = "material"


def list_materials(
    session: Session, ctx: AuditContext, active_only: bool = False
) -> Sequence[MaterialDefinition]:
    require(ctx, Permission.VIEW_QUEUE)
    stmt = (
        select(MaterialDefinition)
        .where(MaterialDefinition.site_id == ctx.site_id)
        .order_by(MaterialDefinition.code)
    )
    if active_only:
        stmt = stmt.where(MaterialDefinition.is_active.is_(True))
    return session.scalars(stmt).all()


def get_material(session: Session, ctx: AuditContext, material_id: uuid.UUID) -> MaterialDefinition:
    require(ctx, Permission.VIEW_QUEUE)
    material = session.get(MaterialDefinition, material_id)
    if material is None or material.site_id != ctx.site_id:
        raise NotFoundError("error.not_found")
    return material


def create_material(
    session: Session, ctx: AuditContext, data: MaterialCreate
) -> MaterialDefinition:
    require(ctx, Permission.MANAGE_MASTER_DATA)
    code = data.code.strip()
    exists = session.scalar(
        select(MaterialDefinition.id).where(
            MaterialDefinition.site_id == ctx.site_id, MaterialDefinition.code == code
        )
    )
    if exists:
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
