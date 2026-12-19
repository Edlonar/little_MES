import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from openmes.materials.models import DefinitionStatus, MaterialType, TrackingRule


class MaterialCreate(BaseModel):
    code: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=200)
    unit: str = Field(default="pcs", min_length=1, max_length=16)
    material_type: MaterialType = MaterialType.FINISHED
    tracking: TrackingRule = TrackingRule.NONE


class MaterialUpdate(BaseModel):
    """Everything but the code, which identifies the material in the ERP and on labels."""

    name: str = Field(min_length=1, max_length=200)
    unit: str = Field(min_length=1, max_length=16)
    material_type: MaterialType
    tracking: TrackingRule


class MaterialRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    code: str
    name: str
    unit: str
    material_type: MaterialType
    tracking: TrackingRule
    is_active: bool


class Parameter(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    value: str = Field(default="", max_length=200)


def parse_parameters(text: str) -> list[Parameter]:
    """One ``name: value`` (or ``name = value``) per line, as typed in the routing form."""
    params: list[Parameter] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        for sep in (":", "="):
            if sep in line:
                name, value = line.split(sep, 1)
                break
        else:
            name, value = line, ""
        params.append(Parameter(name=name.strip(), value=value.strip()))
    return params


def format_parameters(params: list[dict[str, str]]) -> str:
    return "\n".join(f"{p['name']}: {p['value']}" if p.get("value") else p["name"] for p in params)


class OperationData(BaseModel):
    sequence: int = Field(ge=1, le=99999)
    name: str = Field(min_length=1, max_length=200)
    work_unit_id: uuid.UUID
    standard_time: Decimal = Field(ge=0, max_digits=12, decimal_places=4)
    setup_time: Decimal = Field(default=Decimal(0), ge=0, max_digits=12, decimal_places=4)
    parameters: list[Parameter] = []
    instructions: str = Field(default="", max_length=10000)

    @field_validator("parameters")
    @classmethod
    def _unique_names(cls, value: list[Parameter]) -> list[Parameter]:
        names = [p.name.strip().lower() for p in value]
        if len(names) != len(set(names)):
            raise ValueError("parameter names must be unique")
        return value


class BomLineData(BaseModel):
    component_id: uuid.UUID
    quantity: Decimal = Field(gt=0, max_digits=18, decimal_places=6)
    operation_sequence: int | None = Field(
        default=None, ge=1, le=99999, description="Sequence of the consuming operation"
    )


class OperationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    sequence: int
    name: str
    work_unit_id: uuid.UUID
    standard_time: Decimal
    setup_time: Decimal
    parameters: list[Parameter]
    instructions: str


class BomLineRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    component: MaterialRead
    quantity: Decimal
    operation_sequence: int | None


class DefinitionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    material_id: uuid.UUID
    version: int
    status: DefinitionStatus
    notes: str
    validated_at: datetime | None


class RoutingRead(DefinitionRead):
    operations: list[OperationRead]


class BomRead(DefinitionRead):
    lines: list[BomLineRead]
