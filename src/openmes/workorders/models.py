import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import ForeignKey, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from openmes.core.db import Base, Timestamps, UUIDPrimaryKey
from openmes.materials.models import MaterialDefinition


class WorkOrderStatus(StrEnum):
    CREATED = "created"
    PLANNED = "planned"
    RELEASED = "released"
    IN_PROGRESS = "in_progress"
    SUSPENDED = "suspended"
    COMPLETED = "completed"
    CLOSED = "closed"
    CANCELLED = "cancelled"


class WorkOrderOrigin(StrEnum):
    MANUAL = "manual"
    ERP = "erp"


class WorkOrder(UUIDPrimaryKey, Timestamps, Base):
    __tablename__ = "work_order"
    __table_args__ = (UniqueConstraint("site_id", "number"),)

    site_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("site.id"), index=True)
    number: Mapped[str] = mapped_column(String(64))
    material_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("material_definition.id"))
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    status: Mapped[str] = mapped_column(
        String(32), default=WorkOrderStatus.CREATED.value, index=True
    )
    priority: Mapped[int] = mapped_column(default=0)
    planned_start: Mapped[datetime | None] = mapped_column(default=None)
    planned_end: Mapped[datetime | None] = mapped_column(default=None)
    actual_start: Mapped[datetime | None] = mapped_column(default=None)
    actual_end: Mapped[datetime | None] = mapped_column(default=None)
    origin: Mapped[str] = mapped_column(String(16), default=WorkOrderOrigin.MANUAL.value)
    erp_reference: Mapped[str | None] = mapped_column(String(64), default=None)
    notes: Mapped[str] = mapped_column(Text, default="")

    material: Mapped[MaterialDefinition] = relationship(lazy="joined")

    def audit_snapshot(self) -> dict[str, object]:
        return {
            "number": self.number,
            "material": self.material.code if self.material else str(self.material_id),
            "quantity": str(self.quantity),
            "status": self.status,
            "priority": self.priority,
            "planned_start": self.planned_start,
            "planned_end": self.planned_end,
            "origin": self.origin,
            "erp_reference": self.erp_reference,
        }
