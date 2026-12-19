import uuid
from enum import StrEnum

from sqlalchemy import Column, ForeignKey, String, Table, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from openmes.core.db import Base, Timestamps, UUIDPrimaryKey
from openmes.plant.models import WorkUnit


class ReasonKind(StrEnum):
    DOWNTIME = "downtime"
    SCRAP = "scrap"


# Stations a reason is offered on. No row means: offered on every station.
reason_work_unit = Table(
    "reason_work_unit",
    Base.metadata,
    Column("reason_id", ForeignKey("reason.id", ondelete="CASCADE"), primary_key=True),
    Column("work_unit_id", ForeignKey("work_unit.id", ondelete="CASCADE"), primary_key=True),
)


class ReasonCategory(UUIDPrimaryKey, Timestamps, Base):
    """First level of the tree. For downtime, the category says whether it is planned:
    planned stops (breaks, planned maintenance) are taken out of the OEE opening time."""

    __tablename__ = "reason_category"
    __table_args__ = (UniqueConstraint("site_id", "kind", "code"),)

    site_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("site.id"), index=True)
    kind: Mapped[str] = mapped_column(String(16))
    code: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(200))
    planned: Mapped[bool] = mapped_column(default=False)
    sort_order: Mapped[int] = mapped_column(default=0)
    is_archived: Mapped[bool] = mapped_column(default=False)

    reasons: Mapped[list["Reason"]] = relationship(
        back_populates="category", order_by="Reason.sort_order, Reason.code"
    )

    def audit_snapshot(self) -> dict[str, object]:
        return {
            "kind": self.kind,
            "code": self.code,
            "name": self.name,
            "planned": self.planned,
            "sort_order": self.sort_order,
            "is_archived": self.is_archived,
        }


class Reason(UUIDPrimaryKey, Timestamps, Base):
    __tablename__ = "reason"
    __table_args__ = (UniqueConstraint("site_id", "kind", "code"),)

    site_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("site.id"), index=True)
    kind: Mapped[str] = mapped_column(String(16))
    category_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("reason_category.id"), index=True)
    code: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(200))
    # Display order on the shop-floor tablet, within the category.
    sort_order: Mapped[int] = mapped_column(default=0)
    is_archived: Mapped[bool] = mapped_column(default=False)

    category: Mapped[ReasonCategory] = relationship(back_populates="reasons", lazy="joined")
    work_units: Mapped[list[WorkUnit]] = relationship(
        secondary=reason_work_unit, order_by=WorkUnit.code
    )

    @property
    def planned(self) -> bool:
        return self.category.planned

    def audit_snapshot(self) -> dict[str, object]:
        return {
            "kind": self.kind,
            "category": self.category.code if self.category else str(self.category_id),
            "code": self.code,
            "name": self.name,
            "sort_order": self.sort_order,
            "work_units": sorted(u.code for u in self.work_units),
            "is_archived": self.is_archived,
        }
