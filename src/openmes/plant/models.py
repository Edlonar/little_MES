import uuid
from datetime import time
from enum import StrEnum

from sqlalchemy import ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from openmes.core.db import Base, Timestamps, UUIDPrimaryKey


class Level(StrEnum):
    """Levels of the hierarchy below the site (ISA-95 role-based equipment model)."""

    AREA = "area"
    WORK_CENTER = "work_center"  # a production line
    WORK_UNIT = "work_unit"  # a station
    EQUIPMENT = "equipment"


class ExecutionModel(StrEnum):
    """How a line runs (EF-MOD-01). Only discrete is available in the MVP."""

    DISCRETE = "discrete"
    BATCH = "batch"
    CONTINUOUS = "continuous"


AVAILABLE_EXECUTION_MODELS = (ExecutionModel.DISCRETE,)


class PlantNode(UUIDPrimaryKey, Timestamps):
    """Fields shared by every level: a code unique within the parent, a name, archiving."""

    site_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("site.id"), index=True)
    code: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(200))
    sort_order: Mapped[int] = mapped_column(default=0)
    is_archived: Mapped[bool] = mapped_column(default=False)

    def audit_snapshot(self) -> dict[str, object]:
        return {"code": self.code, "name": self.name, "is_archived": self.is_archived}


class Area(PlantNode, Base):
    __tablename__ = "area"
    __table_args__ = (UniqueConstraint("site_id", "code"),)

    work_centers: Mapped[list["WorkCenter"]] = relationship(
        back_populates="area", order_by="WorkCenter.sort_order, WorkCenter.code"
    )

    @property
    def children(self) -> list["WorkCenter"]:
        return self.work_centers


class WorkCenter(PlantNode, Base):
    """A production line. Carries the execution model (discrete, batch, continuous)."""

    __tablename__ = "work_center"
    __table_args__ = (UniqueConstraint("area_id", "code"),)

    area_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("area.id"), index=True)
    execution_model: Mapped[str] = mapped_column(String(16), default=ExecutionModel.DISCRETE.value)

    area: Mapped[Area] = relationship(back_populates="work_centers")
    work_units: Mapped[list["WorkUnit"]] = relationship(
        back_populates="work_center", order_by="WorkUnit.sort_order, WorkUnit.code"
    )

    @property
    def children(self) -> list["WorkUnit"]:
        return self.work_units

    def audit_snapshot(self) -> dict[str, object]:
        return {**super().audit_snapshot(), "execution_model": self.execution_model}


class WorkUnit(PlantNode, Base):
    """A station: where routing operations run and where operators declare."""

    __tablename__ = "work_unit"
    __table_args__ = (UniqueConstraint("work_center_id", "code"),)

    work_center_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("work_center.id"), index=True)

    work_center: Mapped[WorkCenter] = relationship(back_populates="work_units", lazy="joined")
    equipment: Mapped[list["Equipment"]] = relationship(
        back_populates="work_unit", order_by="Equipment.sort_order, Equipment.code"
    )

    @property
    def children(self) -> list["Equipment"]:
        return self.equipment

    @property
    def is_usable(self) -> bool:
        """True when neither the station nor its line nor its area is archived."""
        wc = self.work_center
        return not (self.is_archived or wc.is_archived or wc.area.is_archived)

    @property
    def label(self) -> str:
        return f"{self.code} · {self.name}"


class Equipment(PlantNode, Base):
    __tablename__ = "equipment"
    __table_args__ = (UniqueConstraint("work_unit_id", "code"),)

    work_unit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("work_unit.id"), index=True)
    # Free equipment class (e.g. "CNC lathe"); reusable classes come with V1.
    equipment_class: Mapped[str] = mapped_column(String(64), default="")

    work_unit: Mapped[WorkUnit] = relationship(back_populates="equipment")

    @property
    def children(self) -> list[object]:
        return []

    def audit_snapshot(self) -> dict[str, object]:
        return {**super().audit_snapshot(), "equipment_class": self.equipment_class}


class Shift(UUIDPrimaryKey, Timestamps, Base):
    """A recurring shift of the site's weekly calendar: gives the opening time of the OEE."""

    __tablename__ = "shift"
    __table_args__ = (UniqueConstraint("site_id", "code"),)

    site_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("site.id"), index=True)
    code: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(200))
    start_time: Mapped[time]
    # May be earlier than start_time: the shift then ends the next day (night shift).
    end_time: Mapped[time]
    # ISO weekdays the shift starts on, e.g. "12345" for Monday to Friday.
    weekdays: Mapped[str] = mapped_column(String(7), default="12345")
    break_minutes: Mapped[int] = mapped_column(default=0)
    is_archived: Mapped[bool] = mapped_column(default=False)

    @property
    def duration_minutes(self) -> int:
        start = self.start_time.hour * 60 + self.start_time.minute
        end = self.end_time.hour * 60 + self.end_time.minute
        return (end - start) % (24 * 60) or 24 * 60

    @property
    def opening_minutes(self) -> int:
        """Planned production time of one occurrence (duration minus breaks)."""
        return max(self.duration_minutes - self.break_minutes, 0)

    @property
    def weekly_opening_minutes(self) -> int:
        return self.opening_minutes * len(self.weekdays)

    def audit_snapshot(self) -> dict[str, object]:
        return {
            "code": self.code,
            "name": self.name,
            "start_time": self.start_time.strftime("%H:%M"),
            "end_time": self.end_time.strftime("%H:%M"),
            "weekdays": self.weekdays,
            "break_minutes": self.break_minutes,
            "is_archived": self.is_archived,
        }
