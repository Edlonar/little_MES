"""``openmes`` command line: database, first admin account, translations, server."""

import getpass
from pathlib import Path
from typing import Annotated

import typer

from openmes.core.config import get_settings
from openmes.core.db import make_engine, make_session_factory
from openmes.core.errors import ServiceError
from openmes.core.i18n import CORE_LOCALES_DIR, Translator

app = typer.Typer(help="Open MES command line.", no_args_is_help=True)
db_app = typer.Typer(help="Database migrations.", no_args_is_help=True)
i18n_app = typer.Typer(help="Translation files.", no_args_is_help=True)
app.add_typer(db_app, name="db")
app.add_typer(i18n_app, name="i18n")


@db_app.command("upgrade")
def db_upgrade(revision: str = "head") -> None:
    """Apply database migrations (run after each update)."""
    from openmes.core.migrate import upgrade

    upgrade(make_engine(get_settings().database_url), revision)
    typer.echo(f"Database upgraded to {revision}.")


@app.command("create-admin")
def create_admin(
    username: Annotated[str, typer.Option(prompt=True)] = "admin",
    full_name: str = "",
    site_name: Annotated[str | None, typer.Option(help="Name of the site")] = None,
    password: Annotated[
        str | None,
        typer.Option(help="Read from a prompt when omitted", envvar="OPENMES_ADMIN_PASSWORD"),
    ] = None,
) -> None:
    """Create the site (if needed) and an administrator account."""
    from openmes.audit.service import AuditContext
    from openmes.users import service
    from openmes.users.permissions import Role

    settings = get_settings()
    if password is None:
        password = getpass.getpass("Password: ")
        if password != getpass.getpass("Confirm password: "):
            typer.echo("Passwords do not match.", err=True)
            raise typer.Exit(1)
    factory = make_session_factory(make_engine(settings.database_url))
    translator = Translator([CORE_LOCALES_DIR])
    with factory() as session:
        site = service.get_or_create_site(session, settings.site_code, site_name)
        site.default_language = settings.default_language
        try:
            service.create_user(
                session,
                AuditContext(user=None, site_id=site.id, client_address="cli"),
                settings,
                username=username,
                password=password,
                role=Role.ADMIN,
                full_name=full_name,
                site=site,
            )
        except ServiceError as exc:
            typer.echo(translator.translate("en", exc.key, **exc.params), err=True)
            raise typer.Exit(1) from exc
        session.commit()
    typer.echo(f"Administrator '{username}' created for site {settings.site_code}.")


@i18n_app.command("check")
def i18n_check(
    locales_dir: Annotated[
        Path | None, typer.Option(help="Extra folder of translation files to check")
    ] = None,
    strict: Annotated[bool, typer.Option(help="Also fail on extra (orphan) keys")] = True,
) -> None:
    """List missing and extra keys of each language, compared with English."""
    extra_dir = locales_dir or get_settings().locales_dir
    translator = Translator([CORE_LOCALES_DIR, *filter(None, [extra_dir])])
    failed = False
    for lang, report in sorted(translator.check().items()):
        missing, extra = report["missing"], report["extra"]
        status = "ok" if not missing and not extra else "incomplete"
        typer.echo(f"{lang}: {status} ({len(missing)} missing, {len(extra)} extra)")
        for key in missing:
            typer.echo(f"  missing: {key}")
        for key in extra:
            typer.echo(f"  extra:   {key}")
        failed = failed or bool(missing) or (strict and bool(extra))
    if failed:
        raise typer.Exit(1)


@app.command("serve")
def serve(
    host: str = "127.0.0.1",
    port: int = 8000,
    reload: Annotated[bool, typer.Option(help="Reload on code changes (development)")] = False,
) -> None:
    """Run the web server."""
    import uvicorn

    uvicorn.run("openmes.web.main:create_app", factory=True, host=host, port=port, reload=reload)


if __name__ == "__main__":
    app()
