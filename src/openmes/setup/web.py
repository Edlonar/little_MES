"""First-start wizard pages (M-15). Steps 1 to 3 exist only while no account exists."""

from typing import Annotated, Any
from zoneinfo import available_timezones

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, Response
from sqlalchemy.orm import Session

from openmes.core.config import Settings
from openmes.core.errors import ServiceError
from openmes.reasons import service as reasons
from openmes.setup import service
from openmes.users.permissions import Permission
from openmes.web.context import (
    LANG_COOKIE,
    RequestContext,
    client_address,
    get_db,
    get_settings,
    get_translator,
    requires,
    verify_csrf,
)
from openmes.web.forms import flash, redirect
from openmes.web.templating import render

router = APIRouter(dependencies=[Depends(verify_csrf)])
WIZARD = "setup_wizard"
_TIMEZONES = sorted(available_timezones())


def _state(request: Request) -> dict[str, Any]:
    state = request.session.get(WIZARD)
    return state if isinstance(state, dict) else {}


def _lang(request: Request, settings: Settings) -> str:
    translator = get_translator(request)
    return translator.negotiate(
        _state(request).get("language"),
        request.cookies.get(LANG_COOKIE),
        accept_language=request.headers.get("accept-language"),
        default=settings.default_language,
    )


def _render(
    request: Request, settings: Settings, step: int, status_code: int = 200, **extra: Any
) -> Response:
    return render(
        request,
        "setup/wizard.html",
        lang=_lang(request, settings),
        user=None,
        step=step,
        state=_state(request),
        timezones=_TIMEZONES,
        default_site_code=settings.site_code,
        status_code=status_code,
        **extra,
    )


@router.get("/setup", response_class=HTMLResponse)
def language_step(
    request: Request, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)
) -> Response:
    if not service.needs_setup(db):
        return redirect("/")
    return _render(request, settings, 1)


@router.post("/setup")
def save_language(
    request: Request,
    language: Annotated[str, Form()],
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> Response:
    if not service.needs_setup(db):
        return redirect("/")
    chosen = get_translator(request).supported(language) or settings.default_language
    request.session[WIZARD] = {**_state(request), "language": chosen}
    return redirect("/setup/site")


@router.get("/setup/site", response_class=HTMLResponse)
def site_step(
    request: Request, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)
) -> Response:
    if not service.needs_setup(db):
        return redirect("/")
    return _render(request, settings, 2)


@router.post("/setup/site")
def save_site(
    request: Request,
    site_name: Annotated[str, Form()],
    site_code: Annotated[str, Form()],
    timezone: Annotated[str, Form()],
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> Response:
    if not service.needs_setup(db):
        return redirect("/")
    state = {
        **_state(request),
        "site_name": site_name.strip(),
        "site_code": site_code.strip().upper(),
        "timezone": timezone.strip(),
    }
    request.session[WIZARD] = state
    try:
        from openmes.plant.service import check_timezone

        check_timezone(timezone)
        if not state["site_name"] or not state["site_code"] or len(state["site_code"]) > 32:
            raise ServiceError("error.invalid_input")
    except ServiceError as exc:
        message = get_translator(request).translate(_lang(request, settings), exc.key, **exc.params)
        return _render(request, settings, 2, 400, error=message)
    return redirect("/setup/admin")


@router.get("/setup/admin", response_class=HTMLResponse)
def admin_step(
    request: Request, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)
) -> Response:
    if not service.needs_setup(db):
        return redirect("/")
    if not _state(request).get("site_code"):
        return redirect("/setup/site")
    return _render(request, settings, 3, database=service.database_status(db))


@router.post("/setup/admin")
def create_admin(
    request: Request,
    username: Annotated[str, Form()],
    password: Annotated[str, Form()],
    confirm_password: Annotated[str, Form()],
    full_name: Annotated[str, Form()] = "",
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> Response:
    if not service.needs_setup(db):
        return redirect("/")
    state = _state(request)
    if not state.get("site_code"):
        return redirect("/setup/site")
    lang = _lang(request, settings)
    try:
        if password != confirm_password:
            raise ServiceError("password.mismatch")
        user = service.create_site_and_admin(
            db,
            settings,
            language=lang,
            site_code=state["site_code"],
            site_name=state.get("site_name", state["site_code"]),
            timezone=state.get("timezone", "UTC"),
            username=username,
            full_name=full_name,
            password=password,
            client_address=client_address(request),
        )
    except ServiceError as exc:
        db.rollback()
        message = get_translator(request).translate(lang, exc.key, **exc.params)
        return _render(
            request,
            settings,
            3,
            400,
            error=message,
            database=service.database_status(db),
            form={"username": username, "full_name": full_name},
        )
    db.commit()
    request.session.clear()
    request.session["user_id"] = str(user.id)
    return redirect("/setup/data")


@router.get("/setup/data", response_class=HTMLResponse)
def data_step(ctx: RequestContext = Depends(requires(Permission.MANAGE_MASTER_DATA))) -> Response:
    return render(
        ctx.request,
        "setup/wizard.html",
        lang=ctx.lang,
        user=ctx.user,
        step=4,
        state={},
        site=ctx.user.site,
        database=service.database_status(ctx.db),
    )


@router.post("/setup/data")
def load_data(
    defaults: Annotated[bool, Form()] = False,
    demo: Annotated[bool, Form()] = False,
    next_step: Annotated[str, Form()] = "plant",
    ctx: RequestContext = Depends(requires(Permission.MANAGE_MASTER_DATA)),
) -> Response:
    language = ctx.user.site.default_language
    messages = []
    if defaults:
        count = reasons.load_defaults(ctx.db, ctx.audit, language)
        messages.append(ctx.t("reason.defaults_loaded", n=count))
    if demo:
        loaded = service.load_demo_data(ctx.db, ctx.audit, language)
        messages.append(ctx.t("setup.demo_loaded" if loaded else "setup.demo_exists"))
    ctx.db.commit()
    flash(ctx.request, " ".join(messages) or ctx.t("setup.done"))
    targets = {"plant": "/referential/plant", "import": "/import?kind=materials"}
    return redirect(targets.get(next_step, "/referential/plant"))
