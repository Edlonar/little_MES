from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import ValidationError

from openmes.core.errors import ServiceError
from openmes.materials import service
from openmes.materials.models import MaterialType, TrackingRule
from openmes.materials.schemas import MaterialCreate
from openmes.users.permissions import Permission
from openmes.web.context import RequestContext, get_context, requires, verify_csrf
from openmes.web.templating import render

router = APIRouter(dependencies=[Depends(verify_csrf)])


def _page(ctx: RequestContext, status_code: int = 200, **extra: Any) -> Response:
    return render(
        ctx.request,
        "materials/list.html",
        lang=ctx.lang,
        user=ctx.user,
        materials=service.list_materials(ctx.db, ctx.audit),
        material_types=list(MaterialType),
        tracking_rules=list(TrackingRule),
        status_code=status_code,
        **extra,
    )


@router.get("/materials", response_class=HTMLResponse)
def materials_page(ctx: RequestContext = Depends(get_context)) -> Response:
    return _page(ctx)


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
        service.create_material(ctx.db, ctx.audit, data)
    except ValidationError:
        return _page(ctx, 400, error=ctx.t("error.invalid_input"), form=form)
    except ServiceError as exc:
        ctx.db.rollback()
        return _page(ctx, 400, error=ctx.t(exc.key, **exc.params), form=form)
    ctx.db.commit()
    return RedirectResponse("/materials", status_code=303)
