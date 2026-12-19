import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from openmes.materials.schemas import MaterialRead
from openmes.workorders.lifecycle import Action
from openmes.workorders.models import WorkOrderOrigin, WorkOrderStatus


class WorkOrderCreate(BaseModel):
    number: str | None = Field(default=None, max_length=64, description="Generated if empty")
    material_id: uuid.UUID
    quantity: Decimal = Field(gt=0, max_digits=18, decimal_places=6)
    priority: int = Field(default=0, ge=0, le=1000)
    planned_start: AwareDatetime | None = None
    planned_end: AwareDatetime | None = None
    origin: WorkOrderOrigin = WorkOrderOrigin.MANUAL
    erp_reference: str | None = Field(default=None, max_length=64)
    notes: str = ""

    @model_validator(mode="after")
    def _check_dates(self) -> "WorkOrderCreate":
        if self.planned_start and self.planned_end and self.planned_end < self.planned_start:
            raise ValueError("planned_end must be after planned_start")
        return self


class WorkOrderTransition(BaseModel):
    action: Action
    reason: str | None = Field(default=None, max_length=2000)


class WorkOrderRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    number: str
    material: MaterialRead
    quantity: Decimal
    status: WorkOrderStatus
    priority: int
    planned_start: datetime | None
    planned_end: datetime | None
    actual_start: datetime | None
    actual_end: datetime | None
    origin: WorkOrderOrigin
    erp_reference: str | None
    notes: str
    created_at: datetime
    available_actions: list[Action] = []
