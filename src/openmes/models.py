"""Import every model so that ``Base.metadata`` knows the whole schema (Alembic, tests)."""

from openmes.audit.models import AuditEntry
from openmes.core.db import Base
from openmes.materials.models import Bom, BomLine, MaterialDefinition, Routing, RoutingOperation
from openmes.plant.models import Area, Equipment, Shift, WorkCenter, WorkUnit
from openmes.reasons.models import Reason, ReasonCategory, reason_work_unit
from openmes.users.models import Site, User
from openmes.workorders.models import WorkOrder

__all__ = [
    "Area",
    "AuditEntry",
    "Base",
    "Bom",
    "BomLine",
    "Equipment",
    "MaterialDefinition",
    "Reason",
    "ReasonCategory",
    "Routing",
    "RoutingOperation",
    "Shift",
    "Site",
    "User",
    "WorkCenter",
    "WorkOrder",
    "WorkUnit",
    "reason_work_unit",
]
