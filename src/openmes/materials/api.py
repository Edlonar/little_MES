from fastapi import APIRouter, Depends

from openmes.materials import service
from openmes.materials.schemas import MaterialCreate, MaterialRead
from openmes.web.context import RequestContext, get_context, verify_csrf

router = APIRouter(prefix="/materials", tags=["materials"], dependencies=[Depends(verify_csrf)])


@router.get("", response_model=list[MaterialRead])
def list_materials(ctx: RequestContext = Depends(get_context)) -> list[MaterialRead]:
    return [MaterialRead.model_validate(m) for m in service.list_materials(ctx.db, ctx.audit)]


@router.post("", response_model=MaterialRead, status_code=201)
def create_material(
    data: MaterialCreate, ctx: RequestContext = Depends(get_context)
) -> MaterialRead:
    material = service.create_material(ctx.db, ctx.audit, data)
    ctx.db.commit()
    return MaterialRead.model_validate(material)
