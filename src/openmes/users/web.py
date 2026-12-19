"""Login, logout, own account and user administration pages."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from openmes.core.config import Settings
from openmes.core.errors import ServiceError
from openmes.users import service
from openmes.users.models import User
from openmes.users.permissions import Permission, Role
from openmes.web.context import (
    LANG_COOKIE,
    RequestContext,
    client_address,
    get_context,
    get_db,
    get_language,
    get_optional_user,
    get_settings,
    get_translator,
    requires,
    verify_csrf,
)
from openmes.web.templating import render

router = APIRouter(dependencies=[Depends(verify_csrf)])


def _safe_next(target: str | None) -> str:
    if target and target.startswith("/") and not target.startswith("//"):
        return target
    return "/"


@router.get("/login", response_class=HTMLResponse)
def login_form(
    request: Request,
    next: str | None = None,
    user: User | None = Depends(get_optional_user),
    lang: str = Depends(get_language),
    db: Session = Depends(get_db),
) -> Response:
    if user is not None:
        return RedirectResponse(_safe_next(next), status_code=303)
    from openmes.setup.service import needs_setup

    if needs_setup(db):
        return RedirectResponse("/setup", status_code=303)
    return render(request, "auth/login.html", lang=lang, user=None, next=_safe_next(next))


@router.post("/login", response_class=HTMLResponse)
def login(
    request: Request,
    username: Annotated[str, Form()],
    password: Annotated[str, Form()],
    next: Annotated[str, Form()] = "/",
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    lang: str = Depends(get_language),
) -> Response:
    try:
        user = service.authenticate(
            db, username.strip(), password, settings, client_address(request)
        )
    except ServiceError as exc:
        return render(
            request,
            "auth/login.html",
            lang=lang,
            user=None,
            next=_safe_next(next),
            error=exc.key,
            username=username,
            status_code=401,
        )
    db.commit()
    request.session.clear()
    request.session["user_id"] = str(user.id)
    target = "/account" if user.must_change_password else _safe_next(next)
    return RedirectResponse(target, status_code=303)


@router.post("/logout")
def logout(request: Request) -> Response:
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


@router.post("/language")
def choose_language(
    request: Request,
    language: Annotated[str, Form()],
    next: Annotated[str, Form()] = "/",
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_user),
    settings: Settings = Depends(get_settings),
) -> Response:
    translator = get_translator(request)
    chosen = translator.supported(language)
    response = RedirectResponse(_safe_next(next), status_code=303)
    if chosen is None:
        return response
    if user is not None:
        from openmes.audit.service import AuditContext

        service.set_preferred_language(
            db, AuditContext.for_user(user, client_address(request)), chosen
        )
        db.commit()
    response.set_cookie(
        LANG_COOKIE,
        chosen,
        max_age=365 * 24 * 3600,
        samesite="lax",
        secure=settings.secure_cookies,
        httponly=True,
    )
    return response


@router.get("/account", response_class=HTMLResponse)
def account(ctx: RequestContext = Depends(get_context)) -> Response:
    return render(ctx.request, "account/index.html", lang=ctx.lang, user=ctx.user)


@router.post("/account/password", response_class=HTMLResponse)
def change_password(
    current_password: Annotated[str, Form()],
    new_password: Annotated[str, Form()],
    confirm_password: Annotated[str, Form()],
    ctx: RequestContext = Depends(get_context),
) -> Response:
    try:
        if new_password != confirm_password:
            raise ServiceError("password.mismatch")
        service.change_own_password(ctx.db, ctx.audit, ctx.settings, current_password, new_password)
    except ServiceError as exc:
        ctx.db.rollback()
        return render(
            ctx.request,
            "account/index.html",
            lang=ctx.lang,
            user=ctx.user,
            error=ctx.t(exc.key, **exc.params),
            status_code=400,
        )
    ctx.db.commit()
    return render(
        ctx.request,
        "account/index.html",
        lang=ctx.lang,
        user=ctx.user,
        message=ctx.t("password.changed"),
    )


# --- Administration -------------------------------------------------------------

admin = requires(Permission.MANAGE_USERS)


@router.get("/admin/users", response_class=HTMLResponse)
def users_page(ctx: RequestContext = Depends(admin)) -> Response:
    users = service.list_users(ctx.db, ctx.audit)
    return render(
        ctx.request, "admin/users.html", lang=ctx.lang, user=ctx.user, users=users, roles=list(Role)
    )


@router.post("/admin/users", response_class=HTMLResponse)
def create_user(
    username: Annotated[str, Form()],
    password: Annotated[str, Form()],
    role: Annotated[Role, Form()],
    full_name: Annotated[str, Form()] = "",
    ctx: RequestContext = Depends(admin),
) -> Response:
    try:
        service.create_user(
            ctx.db,
            ctx.audit,
            ctx.settings,
            username=username,
            password=password,
            role=role,
            full_name=full_name,
        )
    except ServiceError as exc:
        ctx.db.rollback()
        return render(
            ctx.request,
            "admin/users.html",
            lang=ctx.lang,
            user=ctx.user,
            users=service.list_users(ctx.db, ctx.audit),
            roles=list(Role),
            error=ctx.t(exc.key, **exc.params),
            form={"username": username, "full_name": full_name, "role": role.value},
            status_code=400,
        )
    ctx.db.commit()
    return RedirectResponse("/admin/users", status_code=303)


@router.get("/admin/users/{user_id}", response_class=HTMLResponse)
def edit_user_page(user_id: uuid.UUID, ctx: RequestContext = Depends(admin)) -> Response:
    target = service.get_user(ctx.db, user_id)
    return render(
        ctx.request,
        "admin/user_edit.html",
        lang=ctx.lang,
        user=ctx.user,
        target=target,
        roles=list(Role),
    )


@router.post("/admin/users/{user_id}", response_class=HTMLResponse)
def edit_user(
    user_id: uuid.UUID,
    role: Annotated[Role, Form()],
    full_name: Annotated[str, Form()] = "",
    is_active: Annotated[bool, Form()] = False,
    ctx: RequestContext = Depends(admin),
) -> Response:
    target = service.get_user(ctx.db, user_id)
    try:
        service.update_user(
            ctx.db, ctx.audit, target, full_name=full_name, role=role, is_active=is_active
        )
    except ServiceError as exc:
        ctx.db.rollback()
        return render(
            ctx.request,
            "admin/user_edit.html",
            lang=ctx.lang,
            user=ctx.user,
            target=service.get_user(ctx.db, user_id),
            roles=list(Role),
            error=ctx.t(exc.key, **exc.params),
            status_code=400,
        )
    ctx.db.commit()
    return RedirectResponse("/admin/users", status_code=303)


@router.post("/admin/users/{user_id}/password", response_class=HTMLResponse)
def reset_password(
    user_id: uuid.UUID,
    new_password: Annotated[str, Form()],
    ctx: RequestContext = Depends(admin),
) -> Response:
    target = service.get_user(ctx.db, user_id)
    try:
        service.reset_password(ctx.db, ctx.audit, ctx.settings, target, new_password)
    except ServiceError as exc:
        ctx.db.rollback()
        return render(
            ctx.request,
            "admin/user_edit.html",
            lang=ctx.lang,
            user=ctx.user,
            target=target,
            roles=list(Role),
            error=ctx.t(exc.key, **exc.params),
            status_code=400,
        )
    ctx.db.commit()
    return render(
        ctx.request,
        "admin/user_edit.html",
        lang=ctx.lang,
        user=ctx.user,
        target=target,
        roles=list(Role),
        message=ctx.t("password.reset_done"),
    )
