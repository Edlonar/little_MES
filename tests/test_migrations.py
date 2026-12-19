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


def test_0003_moves_bom_lines_to_their_own_versions(engine: Engine) -> None:
    """BOM lines attached to a routing version (0002) become a BOM version of the same number."""
    import uuid
    from datetime import UTC, datetime

    from sqlalchemy import MetaData, select

    downgrade(engine, "0002")
    now = datetime.now(UTC)
    ids = {k: uuid.uuid4() for k in ("site", "area", "wc", "wu", "a12", "j4", "r", "op", "line")}
    ts = {"created_at": now, "updated_at": now}
    node = {"site_id": ids["site"], "sort_order": 0, "is_archived": False, **ts}
    rows = [
        (
            "site",
            {
                "id": ids["site"],
                "code": "S",
                "name": "S",
                "timezone": "UTC",
                "default_language": "en",
                **ts,
            },
        ),
        ("area", {"id": ids["area"], "code": "A", "name": "A", **node}),
        (
            "work_center",
            {
                "id": ids["wc"],
                "area_id": ids["area"],
                "code": "L",
                "name": "L",
                "execution_model": "discrete",
                **node,
            },
        ),
        (
            "work_unit",
            {"id": ids["wu"], "work_center_id": ids["wc"], "code": "P", "name": "P", **node},
        ),
    ]
    for code in ("a12", "j4"):
        rows.append(
            (
                "material_definition",
                {
                    "id": ids[code],
                    "site_id": ids["site"],
                    "code": code,
                    "name": code,
                    "unit": "pcs",
                    "material_type": "finished",
                    "tracking": "none",
                    "is_active": True,
                    **ts,
                },
            )
        )
    rows += [
        (
            "routing",
            {
                "id": ids["r"],
                "site_id": ids["site"],
                "material_id": ids["a12"],
                "version": 3,
                "status": "validated",
                "notes": "",
                **ts,
            },
        ),
        (
            "routing_operation",
            {
                "id": ids["op"],
                "routing_id": ids["r"],
                "sequence": 20,
                "name": "Op",
                "work_unit_id": ids["wu"],
                "standard_time": 1,
                "setup_time": 0,
                "parameters": [],
                "instructions": "",
            },
        ),
        (
            "bom_line",
            {
                "id": ids["line"],
                "routing_id": ids["r"],
                "position": 1,
                "component_id": ids["j4"],
                "quantity": 2,
                "operation_id": ids["op"],
            },
        ),
    ]
    old = MetaData()
    old.reflect(engine)
    sqlite = engine.dialect.name == "sqlite"  # reflected UUID columns are CHAR(32) there
    with engine.begin() as conn:
        for name, values in rows:
            if sqlite:
                values = {k: v.hex if isinstance(v, uuid.UUID) else v for k, v in values.items()}
            conn.execute(old.tables[name].insert().values(**values))

    upgrade(engine)
    new = MetaData()
    new.reflect(engine)
    with engine.connect() as conn:
        bom = conn.execute(select(new.tables["bom"])).one()
        line = conn.execute(select(new.tables["bom_line"])).one()

    def as_uuid(value: object) -> uuid.UUID:
        return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))

    assert (as_uuid(bom.material_id), bom.version, bom.status) == (ids["a12"], 3, "validated")
    assert (as_uuid(line.bom_id), line.operation_sequence) == (as_uuid(bom.id), 20)
