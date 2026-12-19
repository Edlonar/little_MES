"""Import every model so that ``Base.metadata`` knows the whole schema (Alembic, tests)."""

from openmes.audit.models import AuditEntry
from openmes.core.db import Base
from openmes.materials.models import MaterialDefinition
from openmes.users.models import Site, User
from openmes.workorders.models import WorkOrder

__all__ = ["AuditEntry", "Base", "MaterialDefinition", "Site", "User", "WorkOrder"]
