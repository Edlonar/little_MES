import uuid
from datetime import time
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from openmes.plant.models import ExecutionModel, Level


class NodeCreate(BaseModel):
    """A new element of the hierarchy. ``parent_id`` is empty for an area (child of the site)."""

    level: Level
    parent_id: uuid.UUID | None = None
    code: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=200)
    sort_order: int = Field(default=0, ge=0, le=100000)
    execution_model: ExecutionModel = ExecutionModel.DISCRETE
    equipment_class: str = Field(default="", max_length=64)

    @model_validator(mode="after")
    def _parent(self) -> Self:
        if (self.level is Level.AREA) != (self.parent_id is None):
            raise ValueError("an area has no parent, every other level needs one")
        return self


class NodeUpdate(BaseModel):
    code: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=200)
    sort_order: int = Field(default=0, ge=0, le=100000)
    execution_model: ExecutionModel = ExecutionModel.DISCRETE
    equipment_class: str = Field(default="", max_length=64)


class NodeRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    code: str
    name: str
    sort_order: int
    is_archived: bool


class EquipmentRead(NodeRead):
    equipment_class: str


class WorkUnitRead(NodeRead):
    equipment: list[EquipmentRead]


class WorkCenterRead(NodeRead):
    execution_model: ExecutionModel
    work_units: list[WorkUnitRead]


class AreaRead(NodeRead):
    work_centers: list[WorkCenterRead]


class SiteUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    timezone: str = Field(min_length=1, max_length=64)
    default_language: str = Field(min_length=2, max_length=16)


class SiteRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    code: str
    name: str
    timezone: str
    default_language: str


class PlantRead(BaseModel):
    site: SiteRead
    areas: list[AreaRead]


class ShiftData(BaseModel):
    code: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=200)
    start_time: time
    end_time: time
    weekdays: str = Field(default="12345", min_length=1, max_length=7)
    break_minutes: int = Field(default=0, ge=0, le=1440)

    @field_validator("weekdays")
    @classmethod
    def _weekdays(cls, value: str) -> str:
        days = sorted(set(value))
        if not days or any(d not in "1234567" for d in days):
            raise ValueError("weekdays are ISO day numbers, 1 (Monday) to 7 (Sunday)")
        return "".join(days)


class ShiftRead(ShiftData):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    is_archived: bool
    opening_minutes: int
