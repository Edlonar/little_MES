"""Test fixtures.

Tests run on an in-memory SQLite database by default. Set ``OPENMES_TEST_DATABASE_URL``
to a PostgreSQL URL to run the same suite on PostgreSQL (done in CI, see ADR-09).
The schema is always built with the Alembic migrations, so they are tested too.
"""

import os
import re
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from openmes.audit.service import AuditContext
from openmes.core.config import Settings
from openmes.core.db import make_engine, make_session_factory
from openmes.core.migrate import upgrade
from openmes.models import Base
from openmes.users import service as users
from openmes.users.models import Site, User
from openmes.users.permissions import Role
from openmes.web.app import create_app

TEST_DATABASE_URL = os.environ.get("OPENMES_TEST_DATABASE_URL")
PASSWORD = "Secret-pass-1"


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    on_postgres = bool(TEST_DATABASE_URL and TEST_DATABASE_URL.startswith("postgresql"))
    skip = pytest.mark.skip(reason="needs OPENMES_TEST_DATABASE_URL pointing to PostgreSQL")
    for item in items:
        if "postgres" in item.keywords and not on_postgres:
            item.add_marker(skip)


@pytest.fixture(scope="session")
def _postgres_engine() -> Iterator[Engine | None]:
    if not TEST_DATABASE_URL:
        yield None
        return
    engine = make_engine(TEST_DATABASE_URL)
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    upgrade(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def engine(_postgres_engine: Engine | None) -> Iterator[Engine]:
    if _postgres_engine is None:
        engine = make_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
        )
        upgrade(engine)
        yield engine
        engine.dispose()
        return
    yield _postgres_engine
    # TRUNCATE does not fire the row-level append-only trigger of audit_entry.
    tables = ", ".join(t.name for t in Base.metadata.sorted_tables)
    with _postgres_engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {tables} CASCADE"))


@pytest.fixture
def settings() -> Settings:
    return Settings(
        database_url=TEST_DATABASE_URL or "sqlite://",
        secret_key="test-secret",
        password_min_length=8,
        max_failed_logins=3,
    )


@pytest.fixture
def db(engine: Engine) -> Iterator[Session]:
    session = make_session_factory(engine)()
    yield session
    session.rollback()
    session.close()


@pytest.fixture
def site(db: Session) -> Site:
    site = users.get_or_create_site(db, "MAIN", "Main plant")
    db.commit()
    return site


def _make_user(db: Session, settings: Settings, site: Site, username: str, role: Role) -> User:
    user = users.create_user(
        db,
        AuditContext(user=None, site_id=site.id),
        settings,
        username=username,
        password=PASSWORD,
        role=role,
        site=site,
    )
    db.commit()
    return user


@pytest.fixture
def admin(db: Session, settings: Settings, site: Site) -> User:
    return _make_user(db, settings, site, "admin", Role.ADMIN)


@pytest.fixture
def lead(db: Session, settings: Settings, site: Site) -> User:
    return _make_user(db, settings, site, "lead", Role.TEAM_LEAD)


@pytest.fixture
def operator(db: Session, settings: Settings, site: Site) -> User:
    return _make_user(db, settings, site, "operator", Role.OPERATOR)


@pytest.fixture
def client(engine: Engine, settings: Settings) -> Iterator[TestClient]:
    app = create_app(settings, engine)
    with TestClient(app, headers={"accept-language": "en"}) as c:
        yield c


_CSRF_RE = re.compile(r'name="csrf_token" value="([^"]+)"')


def csrf_token(client: TestClient) -> str:
    match = _CSRF_RE.search(client.get("/login").text)
    if match is None:  # already logged in: /login redirects, use the account page
        match = _CSRF_RE.search(client.get("/account").text)
    assert match is not None
    return match.group(1)


def login(client: TestClient, username: str, password: str = PASSWORD) -> str:
    """Log in and return the CSRF token to send with later requests."""
    token = csrf_token(client)
    response = client.post(
        "/login",
        data={"username": username, "password": password, "csrf_token": token},
        follow_redirects=False,
    )
    assert response.status_code == 303, response.text
    return csrf_token(client)


def make_producible(db: Session, admin: User, material_id: object) -> None:
    """Give a material a validated routing, so that work orders can be made for it."""
    from decimal import Decimal

    from sqlalchemy import select as _select

    from openmes.materials import service as materials
    from openmes.materials.models import MaterialDefinition, Routing
    from openmes.materials.schemas import OperationData
    from openmes.plant import service as plant
    from openmes.plant.models import Level, WorkUnit
    from openmes.plant.schemas import NodeCreate

    ctx = AuditContext.for_user(admin)
    unit = db.scalars(_select(WorkUnit)).first()
    if unit is None:
        area = plant.create_node(db, ctx, NodeCreate(level=Level.AREA, code="ZA", name="Area"))
        line = plant.create_node(
            db, ctx, NodeCreate(level=Level.WORK_CENTER, parent_id=area.id, code="ZL", name="L")
        )
        node = plant.create_node(
            db, ctx, NodeCreate(level=Level.WORK_UNIT, parent_id=line.id, code="ZP", name="P")
        )
        assert isinstance(node, WorkUnit)
        unit = node
    import uuid as _uuid

    material = db.get(MaterialDefinition, _uuid.UUID(str(material_id)))
    assert material is not None
    routing = materials.create_version(db, ctx, Routing, material)
    materials.add_operation(
        db,
        ctx,
        routing,
        OperationData(sequence=10, name="Op", work_unit_id=unit.id, standard_time=Decimal(1)),
    )
    materials.validate(db, ctx, routing)
    db.commit()
