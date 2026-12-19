"""Per-request dependencies: database session, current user, language, CSRF."""

import secrets
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from openmes.audit.service import AuditContext
from openmes.core.config import Settings
from openmes.core.errors import PermissionDeniedError
from openmes.core.i18n import Translator
from openmes.core.security import new_csrf_token
from openmes.users.models import User
from openmes.users.permissions import Permission

LANG_COOKIE = "openmes_lang"
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


class NotAuthenticatedError(Exception):
    """No valid session: HTML requests are redirected to the login page, API gets 401."""


class CSRFError(Exception):
    pass


def get_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_translator(request: Request) -> Translator:
    translator: Translator = request.app.state.translator
    return translator


def get_db(request: Request) -> Iterator[Session]:
    session: Session = request.app.state.session_factory()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def csrf_token(request: Request) -> str:
    token = request.session.get("csrf")
    if not isinstance(token, str):
        token = new_csrf_token()
        request.session["csrf"] = token
    return token


async def verify_csrf(request: Request) -> None:
    """Check the CSRF token on state-changing requests (header for HTMX/API, field for forms)."""
    if request.method not in UNSAFE_METHODS:
        return
    expected = request.session.get("csrf")
    sent = request.headers.get("x-csrf-token")
    if sent is None:
        content_type = request.headers.get("content-type", "")
        if content_type.startswith(("application/x-www-form-urlencoded", "multipart/form-data")):
            form = await request.form()
            value = form.get("csrf_token")
            sent = value if isinstance(value, str) else None
    if not expected or not sent or not secrets.compare_digest(str(expected), sent):
        raise CSRFError()


def client_address(request: Request) -> str | None:
    return request.client.host if request.client else None


def get_optional_user(request: Request, db: Session = Depends(get_db)) -> User | None:
    raw = request.session.get("user_id")
    if not raw:
        return None
    try:
        user = db.get(User, uuid.UUID(str(raw)))
    except ValueError:
        user = None
    if user is None or not user.is_active:
        request.session.pop("user_id", None)
        return None
    return user


def get_language(
    request: Request,
    user: User | None = Depends(get_optional_user),
    translator: Translator = Depends(get_translator),
    settings: Settings = Depends(get_settings),
) -> str:
    return translator.negotiate(
        user.preferred_language if user else None,
        request.cookies.get(LANG_COOKIE),
        accept_language=request.headers.get("accept-language"),
        default=user.site.default_language if user else settings.default_language,
    )


@dataclass
class RequestContext:
    request: Request
    db: Session
    user: User
    lang: str
    translator: Translator
    settings: Settings

    @property
    def audit(self) -> AuditContext:
        return AuditContext.for_user(self.user, client_address(self.request))

    def t(self, key: str, **params: Any) -> str:
        return self.translator.translate(self.lang, key, **params)


def get_context(
    request: Request,
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_user),
    lang: str = Depends(get_language),
    translator: Translator = Depends(get_translator),
    settings: Settings = Depends(get_settings),
) -> RequestContext:
    if user is None:
        raise NotAuthenticatedError()
    return RequestContext(request, db, user, lang, translator, settings)


def requires(permission: Permission) -> Callable[[RequestContext], RequestContext]:
    """Dependency that also checks a permission (the service layer checks again)."""

    def dependency(ctx: RequestContext = Depends(get_context)) -> RequestContext:
        if not ctx.user.can(permission):
            raise PermissionDeniedError()
        return ctx

    return dependency
