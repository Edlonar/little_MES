import uuid

from pydantic import BaseModel, ConfigDict, Field

from openmes.reasons.models import ReasonKind


class CategoryData(BaseModel):
    code: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=200)
    planned: bool = False


class CategoryCreate(CategoryData):
    kind: ReasonKind


class ReasonData(BaseModel):
    category_id: uuid.UUID
    code: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=200)
    work_unit_ids: list[uuid.UUID] = Field(
        default=[], description="Stations the reason is offered on; empty means every station"
    )


class ReasonRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    code: str
    name: str
    sort_order: int
    is_archived: bool
    planned: bool
    work_unit_ids: list[uuid.UUID] = []


class CategoryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: ReasonKind
    code: str
    name: str
    planned: bool
    sort_order: int
    is_archived: bool
    reasons: list[ReasonRead]
