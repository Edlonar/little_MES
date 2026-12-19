from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect
from sqlalchemy.engine import Engine

from openmes.core.migrate import downgrade, upgrade
from openmes.models import Base


def test_migrations_match_models(engine: Engine) -> None:
    with engine.connect() as conn:
        context = MigrationContext.configure(conn, opts={"compare_type": True})
        diff = compare_metadata(context, Base.metadata)
    assert diff == [], "models and migrations differ: run `alembic revision --autogenerate`"


def test_downgrade_and_upgrade_again(engine: Engine) -> None:
    downgrade(engine, "base")
    assert "work_order" not in inspect(engine).get_table_names()
    upgrade(engine)
    assert {"site", "user_account", "audit_entry", "material_definition", "work_order"} <= set(
        inspect(engine).get_table_names()
    )
