"""Small helpers shared by the HTML form handlers."""

import uuid
from decimal import Decimal, InvalidOperation

from fastapi import Request
from fastapi.responses import RedirectResponse

from openmes.web.context import RequestContext

FLASH_KEY = "flash"


def flash(request: Request, text: str, level: str = "success") -> None:
    """Show ``text`` once, on the next page rendered for this session."""
    request.session[FLASH_KEY] = {"level": level, "text": text}


def redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


def done(
    ctx: RequestContext, url: str, key: str = "message.saved", **params: object
) -> RedirectResponse:
    """Commit, flash a success message and go back to ``url`` (post/redirect/get)."""
    ctx.db.commit()
    flash(ctx.request, ctx.t(key, **params))
    return redirect(url)


def failed(ctx: RequestContext, url: str, key: str, **params: object) -> RedirectResponse:
    """Roll back, flash the error and go back to ``url``."""
    ctx.db.rollback()
    flash(ctx.request, ctx.t(key, **params), "error")
    return redirect(url)


def parse_uuid(value: str | None) -> uuid.UUID | None:
    if not value:
        return None
    try:
        return uuid.UUID(value)
    except ValueError:
        return None


def parse_decimal(value: str) -> Decimal:
    """Accept a comma as decimal separator. Raises ``ValueError``."""
    try:
        return Decimal(value.strip().replace(" ", "").replace(",", ".") or "0")
    except InvalidOperation as exc:
        raise ValueError(value) from exc
