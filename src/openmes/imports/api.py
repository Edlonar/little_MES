"""CSV import, JSON API. The CSV file is the raw request body."""

from typing import Any

from fastapi import APIRouter, Body, Depends, Response
from fastapi.responses import JSONResponse

from openmes.imports import service
from openmes.imports.service import ImportKind, Problem
from openmes.web.context import RequestContext, get_context, verify_csrf

router = APIRouter(tags=["imports"], dependencies=[Depends(verify_csrf)])


@router.post(
    "/imports/{kind}",
    openapi_extra={"requestBody": {"content": {"text/csv": {"schema": {"type": "string"}}}}},
)
def run_import(
    kind: ImportKind,
    body: bytes = Body(media_type="text/csv"),
    commit: bool = False,
    ctx: RequestContext = Depends(get_context),
) -> Response:
    """Check a CSV file and, with ``commit=true``, import it if every line is valid.

    Returns 200 with the per-line report; 422 when the file has errors (nothing imported).
    """

    def problem(p: Problem) -> dict[str, Any]:
        return {"error": p.key, "params": p.params, "message": ctx.t(p.key, **p.params)}

    try:
        text = service.decode(body)
    except UnicodeDecodeError:
        return JSONResponse({"ok": False, "errors": [problem(Problem("import.encoding"))]}, 422)
    preview = service.run(
        ctx.db,
        ctx.audit,
        kind,
        text,
        ctx.translator,
        timezone=ctx.user.site.timezone,
        commit=commit,
    )
    if preview.applied:
        ctx.db.commit()
    else:
        ctx.db.rollback()
    payload = {
        "ok": preview.ok,
        "applied": preview.applied,
        "columns": preview.columns,
        "ignored_columns": preview.ignored_columns,
        "errors": [problem(p) for p in preview.errors],
        "rows": [
            {
                "line": r.line,
                "action": r.action,
                "values": r.values,
                "errors": [problem(p) for p in r.errors],
            }
            for r in preview.rows
        ],
    }
    return JSONResponse(payload, status_code=200 if preview.ok else 422)
