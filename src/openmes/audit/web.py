"""Audit trail viewer and CSV export (EF-ADM-04)."""

from datetime import UTC, date, datetime, time, timedelta

from fastapi import APIRouter, Depends
from fastapi.responses import HTMLResponse, Response

from openmes.audit import service
from openmes.audit.service import AuditFilter
from openmes.users.permissions import Permission
from openmes.web.context import RequestContext, requires
from openmes.web.templating import render

router = APIRouter()
can_view = requires(Permission.VIEW_AUDIT)


def _filter(
    username: str | None,
    entity_type: str | None,
    entity_id: str | None,
    start: date | None,
    end: date | None,
) -> AuditFilter:
    return AuditFilter(
        username=username or None,
        entity_type=entity_type or None,
        entity_id=entity_id or None,
        start=datetime.combine(start, time.min, UTC) if start else None,
        # ``end`` is inclusive in the UI.
        end=datetime.combine(end + timedelta(days=1), time.min, UTC) if end else None,
    )


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


@router.get("/audit", response_class=HTMLResponse)
def audit_page(
    username: str | None = None,
    entity_type: str | None = None,
    entity_id: str | None = None,
    start: str | None = None,
    end: str | None = None,
    ctx: RequestContext = Depends(can_view),
) -> Response:
    flt = _filter(username, entity_type, entity_id, _parse_date(start), _parse_date(end))
    entries = service.search(ctx.db, flt)
    template = "audit/_rows.html" if ctx.request.headers.get("hx-request") else "audit/list.html"
    return render(
        ctx.request,
        template,
        lang=ctx.lang,
        user=ctx.user,
        entries=entries,
        filters={
            "username": username or "",
            "entity_type": entity_type or "",
            "entity_id": entity_id or "",
            "start": start or "",
            "end": end or "",
        },
        query=str(ctx.request.url.query),
    )


@router.get("/audit.csv")
def audit_csv(
    username: str | None = None,
    entity_type: str | None = None,
    entity_id: str | None = None,
    start: str | None = None,
    end: str | None = None,
    ctx: RequestContext = Depends(can_view),
) -> Response:
    flt = _filter(username, entity_type, entity_id, _parse_date(start), _parse_date(end))
    content = service.to_csv(service.search(ctx.db, flt, limit=None))
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    return Response(
        content="\ufeff" + content,  # BOM so that spreadsheet tools detect UTF-8
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="audit-{stamp}.csv"'},
    )
