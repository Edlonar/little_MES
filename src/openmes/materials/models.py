import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import JSON, ForeignKey, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from openmes.core.db import Base, Timestamps, UUIDPrimaryKey
from openmes.plant.models import WorkUnit


class MaterialType(StrEnum):
    RAW = "raw"
    SEMI_FINISHED = "semi_finished"
    FINISHED = "finished"


class TrackingRule(StrEnum):
    NONE = "none"
    LOT = "lot"
    SERIAL = "serial"


class MaterialDefinition(UUIDPrimaryKey, Timestamps, Base):
    __tablename__ = "material_definition"
    __table_args__ = (UniqueConstraint("site_id", "code"),)

    site_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("site.id"), index=True)
    code: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(200))
    unit: Mapped[str] = mapped_column(String(16), default="pcs")
    material_type: Mapped[str] = mapped_column(String(32), default=MaterialType.FINISHED.value)
    tracking: Mapped[str] = mapped_column(String(16), default=TrackingRule.NONE.value)
    is_active: Mapped[bool] = mapped_column(default=True)

    def audit_snapshot(self) -> dict[str, object]:
        return {
            "code": self.code,
            "name": self.name,
            "unit": self.unit,
            "material_type": self.material_type,
            "tracking": self.tracking,
            "is_active": self.is_active,
        }


class DefinitionStatus(StrEnum):
    """Lifecycle of a routing version and of a BOM version."""

    DRAFT = "draft"
    VALIDATED = "validated"
    OBSOLETE = "obsolete"


# Kept for readability where only routings are concerned.
RoutingStatus = DefinitionStatus


class VersionedDefinition(UUIDPrimaryKey, Timestamps):
    """A version of a material's routing or BOM (EF-REF-03).

    Routings and BOMs have their own version numbers. Only a draft can be changed.
    Validating a draft makes the previously validated version obsolete, so a material
    has at most one validated routing and one validated BOM; work orders keep the
    versions they were released with (US-ADM-03).
    """

    site_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("site.id"), index=True)
    material_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("material_definition.id"), index=True)
    version: Mapped[int]
    status: Mapped[str] = mapped_column(String(16), default=DefinitionStatus.DRAFT.value)
    notes: Mapped[str] = mapped_column(Text, default="")
    validated_at: Mapped[datetime | None] = mapped_column(default=None)
    validated_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("user_account.id"), default=None
    )

    @property
    def is_editable(self) -> bool:
        return self.status == DefinitionStatus.DRAFT.value

    def audit_snapshot(self) -> dict[str, object]:
        raise NotImplementedError


class Routing(VersionedDefinition, Base):
    """One version of how a material is made: its operations."""

    __tablename__ = "routing"
    __table_args__ = (UniqueConstraint("material_id", "version"),)

    material: Mapped[MaterialDefinition] = relationship(lazy="joined")
    operations: Mapped[list["RoutingOperation"]] = relationship(
        back_populates="routing",
        order_by="RoutingOperation.sequence",
        cascade="all, delete-orphan",
    )

    def audit_snapshot(self) -> dict[str, object]:
        return {
            "material": self.material.code if self.material else str(self.material_id),
            "version": self.version,
            "status": self.status,
            "operations": [op.summary() for op in self.operations],
        }


class RoutingOperation(UUIDPrimaryKey, Base):
    """An operation of a routing version: station, standard time, expected parameters."""

    __tablename__ = "routing_operation"
    __table_args__ = (UniqueConstraint("routing_id", "sequence"),)

    routing_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("routing.id", ondelete="CASCADE"), index=True
    )
    sequence: Mapped[int]
    name: Mapped[str] = mapped_column(String(200))
    work_unit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("work_unit.id"), index=True)
    # Standard time in minutes per unit produced (theoretical rate = 60 / standard_time).
    standard_time: Mapped[Decimal] = mapped_column(Numeric(12, 4))
    setup_time: Mapped[Decimal] = mapped_column(Numeric(12, 4), default=Decimal(0))
    # Expected parameters, as a list of {"name": ..., "value": ...} (EF-REF-04).
    parameters: Mapped[list[dict[str, str]]] = mapped_column(JSON, default=list)
    instructions: Mapped[str] = mapped_column(Text, default="")

    routing: Mapped[Routing] = relationship(back_populates="operations")
    work_unit: Mapped[WorkUnit] = relationship(lazy="joined")

    def summary(self) -> dict[str, object]:
        return {
            "sequence": self.sequence,
            "name": self.name,
            "work_unit": self.work_unit.code if self.work_unit else str(self.work_unit_id),
            "standard_time": str(self.standard_time),
            "setup_time": str(self.setup_time),
            "parameters": self.parameters,
        }


class Bom(VersionedDefinition, Base):
    """One version of a material's bill of materials."""

    __tablename__ = "bom"
    __table_args__ = (UniqueConstraint("material_id", "version"),)

    material: Mapped[MaterialDefinition] = relationship(lazy="joined")
    lines: Mapped[list["BomLine"]] = relationship(
        back_populates="bom",
        order_by="BomLine.position",
        cascade="all, delete-orphan",
    )

    def audit_snapshot(self) -> dict[str, object]:
        return {
            "material": self.material.code if self.material else str(self.material_id),
            "version": self.version,
            "status": self.status,
            "lines": [line.summary() for line in self.lines],
        }


class BomLine(UUIDPrimaryKey, Base):
    """A component of a BOM version, per unit of the parent material."""

    __tablename__ = "bom_line"
    __table_args__ = (UniqueConstraint("bom_id", "component_id"),)

    bom_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("bom.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(default=0)
    component_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("material_definition.id"))
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    # Sequence of the routing operation where the component is consumed (optional).
    # BOM and routing are versioned separately, so it is matched against the routing
    # version frozen on the work order when the order is released.
    operation_sequence: Mapped[int | None] = mapped_column(default=None)

    bom: Mapped[Bom] = relationship(back_populates="lines")
    component: Mapped[MaterialDefinition] = relationship(lazy="joined")

    def summary(self) -> dict[str, object]:
        return {
            "component": self.component.code if self.component else str(self.component_id),
            "quantity": str(self.quantity),
            "operation_sequence": self.operation_sequence,
        }
