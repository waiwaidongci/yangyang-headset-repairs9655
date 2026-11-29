from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.enums import OrderKind


class WarehouseInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    code: str = Field(min_length=2, max_length=32, pattern=r"^[A-Za-z0-9._-]+$")
    name: str = Field(min_length=1, max_length=120)
    on_hand: int = Field(0, ge=0, le=100_000)


class WarehouseItem(BaseModel):
    id: UUID
    code: str
    name: str
    on_hand: int
    updated_at: datetime


class ShiftInput(BaseModel):
    """One repair shift observation.

    ``stopped_for_parts`` marks a shift stopped for missing parts: ``repaired``
    is then only a lower bound until the backlog is reported through
    ``actual_failures`` (which, once set, is the real count for the same shift
    and must be at least ``repaired``). ``shift_key`` identifies the shift
    within its warehouse and defaults to ``id``.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)
    id: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._-]+$")
    shift_key: str | None = Field(None, min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._-]+$")
    shift_date: date
    sessions: float = Field(ge=1, le=250)
    mean_age_days: float = Field(ge=1, le=1500)
    wet_cleans: float = Field(ge=0, le=80)
    loan_hours: float = Field(ge=1, le=2000)
    repaired: int = Field(ge=0, le=100)
    stopped_for_parts: bool = False
    actual_failures: int | None = Field(None, ge=0, le=100)

    @model_validator(mode="after")
    def check_backlog(self):
        if self.shift_key is None:
            self.shift_key = self.id
        if self.actual_failures is not None:
            if not self.stopped_for_parts:
                raise ValueError("actual_failures is only valid for a stopped shift.")
            if self.actual_failures < self.repaired:
                raise ValueError("actual_failures cannot be below repaired.")
        return self


class ShiftItem(BaseModel):
    id: UUID
    warehouse_id: UUID
    shift_key: str
    shift_date: date
    sessions: float
    mean_age_days: float
    wet_cleans: float
    loan_hours: float
    repaired: int
    stopped_for_parts: bool
    actual_failures: int | None
    backlog_reported_at: datetime | None
    created_at: datetime


class BacklogInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    actual_failures: int = Field(ge=0, le=100)


class ForecastInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    regularization: float = Field(0.05, ge=0.001, le=10)


class WarehouseTarget(BaseModel):
    warehouse_id: UUID
    warehouse_code: str
    expected_failures: float
    target: int
    on_hand: int
    gap: int
    in_transit: int
    profile_shift_id: UUID
    profile_shift_key: str
    profile_shift_date: date


class ForecastItem(BaseModel):
    id: UUID
    version: int
    parameters: dict
    diagnostics: dict
    created_at: datetime


class ForecastDetail(ForecastItem):
    warehouses: list[WarehouseTarget]


class ConfirmedOrderInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    total_quantity: int = Field(ge=0, le=1_000_000)
    note: str | None = Field(None, max_length=600)


class RequisitionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    forecast_id: UUID | None = None


class ReallocationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    to_warehouse_id: UUID
    quantity: int = Field(ge=1, le=1_000_000)
    from_warehouse_id: UUID | None = None


class ReceiptInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    warehouse_id: UUID
    quantity: int = Field(ge=1, le=1_000_000)


class OrderLine(BaseModel):
    id: UUID
    warehouse_id: UUID
    warehouse_code: str
    quantity: int
    received: int
    origin: str
    in_transit: int


class OrderItem(BaseModel):
    id: UUID
    kind: OrderKind
    total_quantity: int
    allocated: int
    unallocated: int
    received: int
    basis: dict
    created_at: datetime


class OrderDetail(OrderItem):
    lines: list[OrderLine]


class MoveItem(BaseModel):
    id: UUID
    order_id: UUID
    to_warehouse_id: UUID
    to_warehouse_code: str
    quantity: int
    sources: list[dict]
    created_at: datetime


class ReceiptItem(BaseModel):
    id: UUID
    order_id: UUID
    warehouse_id: UUID
    warehouse_code: str
    quantity: int
    applied: list[dict]
    created_at: datetime
