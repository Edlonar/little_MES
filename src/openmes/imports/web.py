"""CSV import page (M-11, import part): upload, preview with errors, then import."""

from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.responses import HTMLResponse, Response

from openmes.core.errors import PermissionDeniedError
from openmes.imports import service
from openmes.imports.service import ImportKind, Preview, Problem
from openmes.web.context import RequestContext, get_context, verify_csrf
from openmes.web.forms import flash, redirect
from openmes.web.templating import render

router = APIRouter(dependencies=[Depends(verify_csrf)])


def _kind(value: str) -> ImportKind:
    return ImportKind(value) if value in set(ImportKind) else ImportKind.MATERIALS


def _check(ctx: RequestContext, kind: ImportKind) -> None:
    if not ctx.user.can(service.PERMISSIONS[kind]):
        raise PermissionDeniedError()


def _page(
    ctx: RequestContext,
    kind: ImportKind,
    preview: Preview | None = None,
    content: str = "",
    filename: str = "",
    status_code: int = 200,
) -> Response:
    def problem(p: Problem) -> str:
        params = dict(p.params)
        if "column" in params:
            params["column"] = ctx.t(service.column_key(kind, params["column"]))
        return ctx.t(p.key, **params)

    return render(
        ctx.request,
        "imports/form.html",
        lang=ctx.lang,
        user=ctx.user,
        kind=kind.value,
        kinds=[k for k in ImportKind if ctx.user.can(service.PERMISSIONS[k])],
        fields=service.FIELDS[kind],
        required=service.REQUIRED[kind],
        column_label=lambda name: ctx.t(service.column_key(kind, name)),
        preview=preview,
        problem=problem,
        content=content,
        filename=filename,
        status_code=status_code,
    )


@router.get("/import", response_class=HTMLResponse)
def import_page(kind: str = "materials", ctx: RequestContext = Depends(get_context)) -> Response:
    selected = _kind(kind)
    _check(ctx, selected)
    return _page(ctx, selected)


@router.get("/import/{kind}/template.csv")
def import_template(kind: ImportKind, ctx: RequestContext = Depends(get_context)) -> Response:
    _check(ctx, kind)
    body = "\ufeff" + service.template(ctx.translator, kind, ctx.lang)
    return Response(
        body,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{kind.value}.csv"'},
    )


@router.post("/import", response_class=HTMLResponse)
async def run_import(
    kind: Annotated[str, Form()],
    file: Annotated[UploadFile | None, File()] = None,
    content: Annotated[str, Form()] = "",
    filename: Annotated[str, Form()] = "",
    confirm: Annotated[str, Form()] = "",
    ctx: RequestContext = Depends(get_context),
) -> Response:
    """Preview the uploaded file; with ``confirm``, import the previewed content."""
    selected = _kind(kind)
    _check(ctx, selected)
    if file is not None and file.filename:
        data = await file.read(service.MAX_BYTES + 1)
        filename = file.filename
        try:
            content = service.decode(data)
        except UnicodeDecodeError:
            preview = Preview(kind=selected, errors=[Problem("import.encoding")])
            return _page(ctx, selected, preview, status_code=400)
        confirm = ""
    if not content:
        preview = Preview(kind=selected, errors=[Problem("import.no_file")])
        return _page(ctx, selected, preview, status_code=400)
    preview = service.run(
        ctx.db,
        ctx.audit,
        selected,
        content,
        ctx.translator,
        timezone=ctx.user.site.timezone,
        commit=bool(confirm),
        filename=filename or None,
    )
    if preview.applied:
        ctx.db.commit()
        flash(
            ctx.request,
            ctx.t(
                "import.done",
                created=preview.count("create"),
                updated=preview.count("update"),
                unchanged=preview.count("unchanged"),
            ),
        )
        return redirect("/materials" if selected is ImportKind.MATERIALS else "/work-orders")
    ctx.db.rollback()
    return _page(
        ctx,
        selected,
        preview,
        content=content,
        filename=filename,
        status_code=200 if preview.ok else 400,
    )
