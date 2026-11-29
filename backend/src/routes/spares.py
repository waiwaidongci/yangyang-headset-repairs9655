from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query

from src.cache import write_allowed
from src.enums import Role
from src.errors import Problem
from src.principal import current_user, require
from src.schemas import spares as schemas
from src.services import spares


router = APIRouter(prefix="/spares", tags=["Spare parts"])


def _quota(name, user, limit):
    if not write_allowed(f"spares:{name}:{user['id']}", limit):
        raise Problem(429, "spares_limited", "Request quota reached; try again next minute.")


# --------------------------------------------------------------------------- #
# Warehouses and shifts
# --------------------------------------------------------------------------- #

@router.get("/warehouses", response_model=list[schemas.WarehouseItem])
def list_warehouses(_user=Depends(current_user)):
    return spares.list_warehouses()


@router.post("/warehouses", response_model=schemas.WarehouseItem, status_code=201)
def create_warehouse(data: schemas.WarehouseInput, user=Depends(require(Role.ANALYST))):
    _quota("warehouse", user, 30)
    return spares.create_warehouse(data, user["id"])


@router.get("/warehouses/{warehouse_id}/shifts", response_model=list[schemas.ShiftItem])
def list_shifts(
    warehouse_id: UUID,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user=Depends(current_user),
):
    return spares.list_shifts(warehouse_id, limit, offset)


@router.post("/warehouses/{warehouse_id}/shifts", response_model=schemas.ShiftItem, status_code=201)
def record_shift(
    warehouse_id: UUID, data: schemas.ShiftInput, user=Depends(require(Role.ANALYST)),
):
    _quota("shift", user, 120)
    return spares.record_shift(warehouse_id, data, user["id"])


@router.put("/shifts/{shift_id}/backlog", response_model=schemas.ShiftItem)
def report_backlog(shift_id: UUID, data: schemas.BacklogInput, user=Depends(require(Role.ANALYST))):
    _quota("backlog", user, 120)
    return spares.report_backlog(shift_id, data, user["id"])


# --------------------------------------------------------------------------- #
# Forecast
# --------------------------------------------------------------------------- #

@router.get("/forecasts", response_model=list[schemas.ForecastItem])
def list_forecasts(
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user=Depends(current_user),
):
    return spares.list_forecasts(limit, offset)


@router.get("/forecasts/latest", response_model=schemas.ForecastDetail)
def latest_forecast(_user=Depends(current_user)):
    return spares.read_forecast()


@router.get("/forecasts/{forecast_id}", response_model=schemas.ForecastDetail)
def read_forecast(forecast_id: UUID, _user=Depends(current_user)):
    return spares.read_forecast(forecast_id)


@router.post("/forecasts", response_model=schemas.ForecastDetail, status_code=201)
def create_forecast(data: schemas.ForecastInput, user=Depends(require(Role.ANALYST))):
    _quota("forecast", user, 20)
    return spares.run_forecast(data, user["id"])


# --------------------------------------------------------------------------- #
# Orders
# --------------------------------------------------------------------------- #

@router.get("/orders", response_model=list[schemas.OrderItem])
def list_orders(
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user=Depends(current_user),
):
    return spares.list_orders(limit, offset)


@router.get("/orders/{order_id}", response_model=schemas.OrderDetail)
def read_order(order_id: UUID, _user=Depends(current_user)):
    return spares.read_order(order_id)


@router.post("/orders/confirm", response_model=schemas.OrderDetail, status_code=201)
def confirm_order(
    data: schemas.ConfirmedOrderInput,
    key: Annotated[str | None, Header(alias="Idempotency-Key", min_length=1, max_length=96)] = None,
    user=Depends(require(Role.ANALYST)),
):
    _quota("order", user, 30)
    return spares.confirm_order(data, user["id"], key)


@router.post("/orders/requisition", response_model=schemas.OrderDetail, status_code=201)
def requisition(
    data: schemas.RequisitionInput,
    key: Annotated[str | None, Header(alias="Idempotency-Key", min_length=1, max_length=96)] = None,
    user=Depends(require(Role.ANALYST)),
):
    _quota("order", user, 30)
    return spares.requisition(data, user["id"], key)


@router.post("/orders/{order_id}/reallocations", response_model=schemas.MoveItem, status_code=201)
def reallocate(
    order_id: UUID,
    data: schemas.ReallocationInput,
    key: Annotated[str | None, Header(alias="Idempotency-Key", min_length=1, max_length=96)] = None,
    user=Depends(require(Role.ANALYST)),
):
    _quota("reallocate", user, 60)
    return spares.reallocate(order_id, data, user["id"], key)


@router.post("/orders/{order_id}/receipts", response_model=schemas.ReceiptItem, status_code=201)
def receive(
    order_id: UUID,
    data: schemas.ReceiptInput,
    key: Annotated[str | None, Header(alias="Idempotency-Key", min_length=1, max_length=96)] = None,
    user=Depends(require(Role.ANALYST)),
):
    _quota("receive", user, 120)
    return spares.receive(order_id, data, user["id"], key)
