"""Application factory."""

from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.engine import Engine
from starlette.middleware.sessions import SessionMiddleware

from openmes import __version__
from openmes.audit import web as audit_web
from openmes.core.config import Settings, get_settings
from openmes.core.db import make_engine, make_session_factory
from openmes.core.errors import ServiceError
from openmes.core.i18n import CORE_LOCALES_DIR, Translator
from openmes.imports import api as imports_api
from openmes.imports import web as imports_web
from openmes.materials import api as materials_api
from openmes.materials import web as materials_web
from openmes.plant import api as plant_api
from openmes.plant import web as plant_web
from openmes.reasons import api as reasons_api
from openmes.reasons import web as reasons_web
from openmes.setup import web as setup_web
from openmes.users import web as users_web
from openmes.web.context import CSRFError, NotAuthenticatedError
from openmes.web.templating import make_templates, render
from openmes.workorders import api as workorders_api
from openmes.workorders import web as workorders_web

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
API_PREFIX = "/api/v1"


def _is_api(request: Request) -> bool:
    return request.url.path.startswith(API_PREFIX)


def _lang(request: Request) -> str:
    translator: Translator = request.app.state.translator
    settings: Settings = request.app.state.settings
    return translator.negotiate(
        request.cookies.get("openmes_lang"),
        accept_language=request.headers.get("accept-language"),
        default=settings.default_language,
    )


def create_app(settings: Settings | None = None, engine: Engine | None = None) -> FastAPI:
    settings = settings or get_settings()
    engine = engine or make_engine(settings.database_url, pool_pre_ping=True)

    app = FastAPI(
        title="Open MES",
        version=__version__,
        docs_url=f"{API_PREFIX}/docs",
        openapi_url=f"{API_PREFIX}/openapi.json",
        redoc_url=None,
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = make_session_factory(engine)
    app.state.translator = Translator([CORE_LOCALES_DIR, *filter(None, [settings.locales_dir])])
    app.state.templates = make_templates()

    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.secret_key,
        session_cookie="openmes_session",
        max_age=settings.session_max_age_seconds,
        same_site="lax",
        https_only=settings.secure_cookies,
    )
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    app.include_router(users_web.router, include_in_schema=False)
    app.include_router(workorders_web.router, include_in_schema=False)
    app.include_router(materials_web.router, include_in_schema=False)
    app.include_router(audit_web.router, include_in_schema=False)
    app.include_router(plant_web.router, include_in_schema=False)
    app.include_router(reasons_web.router, include_in_schema=False)
    app.include_router(imports_web.router, include_in_schema=False)
    app.include_router(setup_web.router, include_in_schema=False)
    app.include_router(workorders_api.router, prefix=API_PREFIX)
    app.include_router(materials_api.router, prefix=API_PREFIX)
    app.include_router(plant_api.router, prefix=API_PREFIX)
    app.include_router(reasons_api.router, prefix=API_PREFIX)
    app.include_router(imports_api.router, prefix=API_PREFIX)

    @app.get(f"{API_PREFIX}/health", tags=["system"])
    def health() -> dict[str, str]:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return {"status": "ok", "version": __version__}

    @app.exception_handler(NotAuthenticatedError)
    async def _not_authenticated(request: Request, _exc: NotAuthenticatedError) -> Response:
        if _is_api(request):
            return JSONResponse({"error": "error.not_authenticated"}, status_code=401)
        target = request.url.path
        if request.url.query:
            target += "?" + request.url.query
        login_url = f"/login?next={quote(target)}"
        if request.headers.get("hx-request"):
            return Response(status_code=401, headers={"HX-Redirect": login_url})
        return RedirectResponse(login_url, status_code=303)

    @app.exception_handler(CSRFError)
    async def _csrf(request: Request, _exc: CSRFError) -> Response:
        return _error_response(request, "error.csrf", 403)

    @app.exception_handler(ServiceError)
    async def _service_error(request: Request, exc: ServiceError) -> Response:
        return _error_response(request, exc.key, exc.status_code, **exc.params)

    return app


def _error_response(request: Request, key: str, status_code: int, **params: object) -> Response:
    translator: Translator = request.app.state.translator
    lang = _lang(request)
    message = translator.translate(lang, key, **params)
    if _is_api(request):
        return JSONResponse({"error": key, "message": message}, status_code=status_code)
    return render(
        request, "error.html", lang=lang, user=None, message=message, status_code=status_code
    )
