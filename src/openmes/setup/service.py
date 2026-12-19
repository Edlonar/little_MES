"""First start of an instance (UC-01).

The wizard is open only while the database has no user account. It creates the
site and the first administrator in one transaction, then the administrator
chooses the starting data: default reason set, demo data, or nothing.
"""

from dataclasses import dataclass
from datetime import time
from decimal import Decimal

from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from openmes.audit import service as audit
from openmes.audit.service import AuditContext
from openmes.core.config import Settings
from openmes.core.errors import ConflictError, ServiceError
from openmes.core.migrate import alembic_config
from openmes.materials import service as materials
from openmes.materials.models import Bom, MaterialType, Routing, TrackingRule
from openmes.materials.schemas import BomLineData, MaterialCreate, OperationData, Parameter
from openmes.plant import service as plant
from openmes.plant.models import Level
from openmes.plant.schemas import NodeCreate, ShiftData
from openmes.users import service as users
from openmes.users.models import Site, User
from openmes.users.permissions import Role


def needs_setup(session: Session) -> bool:
    return not session.scalar(select(func.count()).select_from(User))


@dataclass(frozen=True)
class DatabaseStatus:
    dialect: str
    server_version: str
    current_revision: str | None
    head_revision: str | None

    @property
    def up_to_date(self) -> bool:
        return self.current_revision == self.head_revision


def database_status(session: Session) -> DatabaseStatus:
    connection = session.connection()
    dialect = connection.dialect
    version = ".".join(str(part) for part in (dialect.server_version_info or ())[:2])
    current = MigrationContext.configure(connection).get_current_revision()
    head = ScriptDirectory.from_config(alembic_config()).get_current_head()
    return DatabaseStatus(dialect.name, version, current, head)


def create_site_and_admin(
    session: Session,
    settings: Settings,
    *,
    language: str,
    site_code: str,
    site_name: str,
    timezone: str,
    username: str,
    full_name: str,
    password: str,
    client_address: str | None = None,
) -> User:
    if not needs_setup(session):
        raise ConflictError("setup.already_done")
    site_code = site_code.strip().upper()
    if not site_code or len(site_code) > 32 or not site_name.strip():
        raise ServiceError("error.invalid_input")
    timezone = plant.check_timezone(timezone)
    site = session.scalar(select(Site).where(Site.code == site_code))
    if site is None:
        site = Site(code=site_code, name=site_name.strip())
        session.add(site)
    site.name = site_name.strip()
    site.timezone = timezone
    site.default_language = language
    session.flush()
    ctx = AuditContext(user=None, site_id=site.id, client_address=client_address)
    audit.record(
        session,
        ctx,
        entity_type="site",
        entity_id=site.id,
        action="create",
        after={"code": site.code, "name": site.name, "timezone": timezone, "language": language},
    )
    return users.create_user(
        session,
        ctx,
        settings,
        username=username,
        password=password,
        role=Role.ADMIN,
        full_name=full_name,
        preferred_language=language,
        site=site,
    )


_DEMO_NAMES = {
    "en": {
        "area": "Machining shop",
        "line": "Line 1",
        "stations": ["Cutting", "Machining", "Deburring", "Inspection"],
        "morning": "Morning",
        "afternoon": "Afternoon",
        "length": "length",
        "program": "program",
        "materials": {
            "A12": "Housing A12",
            "A12-B": "A12 blank",
            "M8": "M8 insert",
            "J4": "J4 gasket",
        },
    },
    "fr": {
        "area": "Atelier usinage",
        "line": "Ligne 1",
        "stations": ["Débit", "Usinage", "Ébavurage", "Contrôle"],
        "morning": "Matin",
        "afternoon": "Après-midi",
        "length": "longueur",
        "program": "programme",
        "materials": {
            "A12": "Carter A12",
            "A12-B": "Brut A12",
            "M8": "Insert M8",
            "J4": "Joint J4",
        },
    },
}


def load_demo_data(session: Session, ctx: AuditContext, language: str) -> bool:
    """A small machining line with a validated routing and BOM, to try the MVP end to end.

    Returns False (and changes nothing) if the demo data is already there.
    """
    if materials.find_material(session, ctx, "A12") is not None:
        return False
    names = _DEMO_NAMES.get(language.split("-")[0], _DEMO_NAMES["en"])
    area = plant.create_node(
        session, ctx, NodeCreate(level=Level.AREA, code="USI", name=str(names["area"]))
    )
    line = plant.create_node(
        session,
        ctx,
        NodeCreate(level=Level.WORK_CENTER, parent_id=area.id, code="L1", name=str(names["line"])),
    )
    stations = []
    for index, station_name in enumerate(names["stations"], start=1):
        stations.append(
            plant.create_node(
                session,
                ctx,
                NodeCreate(
                    level=Level.WORK_UNIT,
                    parent_id=line.id,
                    code=f"P-{index}0",
                    name=station_name,
                    sort_order=index * 10,
                ),
            )
        )
    plant.create_node(
        session,
        ctx,
        NodeCreate(
            level=Level.EQUIPMENT,
            parent_id=stations[1].id,
            code="CN-01",
            name="CNC 01",
            equipment_class="CNC",
        ),
    )
    plant.create_shift(
        session,
        ctx,
        ShiftData(
            code="AM",
            name=str(names["morning"]),
            start_time=time(5),
            end_time=time(13),
            break_minutes=30,
        ),
    )
    plant.create_shift(
        session,
        ctx,
        ShiftData(
            code="PM",
            name=str(names["afternoon"]),
            start_time=time(13),
            end_time=time(21),
            break_minutes=30,
        ),
    )
    material_names: dict[str, str] = names["materials"]  # type: ignore[assignment]
    specs = {
        "A12": (MaterialType.FINISHED, TrackingRule.LOT),
        "A12-B": (MaterialType.RAW, TrackingRule.LOT),
        "M8": (MaterialType.RAW, TrackingRule.NONE),
        "J4": (MaterialType.RAW, TrackingRule.NONE),
    }
    created = {
        code: materials.create_material(
            session,
            ctx,
            MaterialCreate(
                code=code, name=material_names[code], material_type=kind, tracking=tracking
            ),
        )
        for code, (kind, tracking) in specs.items()
    }
    routing = materials.create_version(session, ctx, Routing, created["A12"])
    times = ["0.5", "0.8", "0.3", "0.4"]
    params: list[list[Parameter]] = [
        [Parameter(name=str(names["length"]), value="120 mm")],
        [Parameter(name=str(names["program"]), value="A12-OP20")],
        [],
        [],
    ]
    for index, station in enumerate(stations):
        materials.add_operation(
            session,
            ctx,
            routing,
            OperationData(
                sequence=(index + 1) * 10,
                name=station.name,
                work_unit_id=station.id,
                standard_time=Decimal(times[index]),
                parameters=params[index],
            ),
        )
    materials.validate(session, ctx, routing)
    bom = materials.create_version(session, ctx, Bom, created["A12"])
    for code, quantity, sequence in (("A12-B", 1, 10), ("M8", 2, 20), ("J4", 1, 40)):
        materials.add_bom_line(
            session,
            ctx,
            bom,
            BomLineData(
                component_id=created[code].id,
                quantity=Decimal(quantity),
                operation_sequence=sequence,
            ),
        )
    materials.validate(session, ctx, bom)
    return True
