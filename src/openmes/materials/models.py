import uuid
from enum import StrEnum

from sqlalchemy import ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from openmes.core.db import Base, Timestamps, UUIDPrimaryKey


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
