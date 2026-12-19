import uuid

from pydantic import BaseModel, ConfigDict, Field

from openmes.materials.models import MaterialType, TrackingRule


class MaterialCreate(BaseModel):
    code: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=200)
    unit: str = Field(default="pcs", min_length=1, max_length=16)
    material_type: MaterialType = MaterialType.FINISHED
    tracking: TrackingRule = TrackingRule.NONE


class MaterialRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    code: str
    name: str
    unit: str
    material_type: MaterialType
    tracking: TrackingRule
    is_active: bool
