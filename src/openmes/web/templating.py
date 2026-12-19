from pathlib import Path
from typing import Any

from fastapi import Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from openmes import __version__
from openmes.core.i18n import Translator, format_datetime, format_number
from openmes.users.models import User
from openmes.users.permissions import Permission
from openmes.web.context import csrf_token

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"


def make_templates() -> Jinja2Templates:
    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
    templates.env.globals["Permission"] = Permission
    templates.env.globals["version"] = __version__
    return templates


def render(
    request: Request,
    template: str,
    *,
    lang: str,
    user: User | None,
    status_code: int = 200,
    headers: dict[str, str] | None = None,
    **context: Any,
) -> HTMLResponse:
    translator: Translator = request.app.state.translator
    templates: Jinja2Templates = request.app.state.templates
    tz = user.site.timezone if user else "UTC"

    def t(key: str, **params: Any) -> str:
        return translator.translate(lang, key, **params)

    base = {
        "t": t,
        "lang": lang,
        "user": user,
        "csrf_token": csrf_token(request),
        "languages": [(code, translator.language_name(code)) for code in translator.languages],
        "fmt_dt": lambda value: format_datetime(value, lang, tz),
        "fmt_num": lambda value: format_number(value, lang),
        "can": (lambda perm: user.can(perm)) if user else (lambda perm: False),
        "is_htmx": request.headers.get("hx-request") == "true",
    }
    flashed = request.session.pop("flash", None) if "session" in request.scope else None
    if isinstance(flashed, dict) and "error" not in context and "message" not in context:
        base["error" if flashed.get("level") == "error" else "message"] = flashed.get("text")
    base.update(context)
    return templates.TemplateResponse(
        request, template, base, status_code=status_code, headers=headers
    )
