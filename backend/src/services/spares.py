"""Spare-parts replenishment: forecasting, procurement, reallocation and receipts.

Business rules encoded here:

* A shift stopped for missing parts reports ``repaired`` as a lower bound only,
  until its backlog is fully reported; the real count then replaces the bound
  and the forecast is refitted from it.
* Warehouses stock to the 90th percentile of next-shift predicted failures.
* A procurement confirmation keeps its confirmed total even when it cannot be
  allocated at once; the remainder stays unallocated.
* Undelivered quantity is reallocated to warehouses with a gap. Only quantity
  that has not yet arrived can move, so a batch that already landed stays in its
  receiving warehouse; a reallocation confirmed first is received at the new
  destination.
* A new requisition only covers the shortfall that neither on-hand nor
  in-transit stock fills.
* Replaying a receipt request key never adds stock twice.
"""
from uuid import UUID

from src.database import pool
from src.domain import spares as forecast
from src.enums import OrderKind
from src.errors import Problem
from src.models import audit, spares


# --------------------------------------------------------------------------- #
# Warehouses and shifts
# --------------------------------------------------------------------------- #

def list_warehouses():
    with pool.connection() as conn:
        return spares.warehouse_rows(conn)


def create_warehouse(data, actor_id):
    with pool.connection() as conn:
        if spares.warehouse_by_code(conn, data.code) is not None:
            raise Problem(409, "warehouse_conflict", "That warehouse code already exists.")
        item = spares.create_warehouse(conn, data.code, data.name, data.on_hand)
        audit.record(conn, actor_id, "spares.warehouse_created", item["id"], {"code": data.code})
    return item


def list_shifts(warehouse_id, limit, offset):
    with pool.connection() as conn:
        if not spares.warehouse_exists(conn, warehouse_id):
            raise Problem(404, "warehouse_missing", "Warehouse was not found.")
        return spares.shifts_for_warehouse(conn, warehouse_id, limit, offset)


def record_shift(warehouse_id, data, actor_id):
    if data.actual_failures is not None and data.actual_failures < data.repaired:
        raise Problem(422, "invalid_backlog", "Actual failures cannot be below the repaired count.")
    with pool.connection() as conn:
        if not spares.warehouse_exists(conn, warehouse_id):
            raise Problem(404, "warehouse_missing", "Warehouse was not found.")
        existing = conn.execute(
            "SELECT id FROM spares_shifts WHERE warehouse_id=%s AND shift_key=%s",
            (warehouse_id, data.shift_key),
        ).fetchone()
        if existing is not None:
            raise Problem(409, "shift_conflict", "That shift key already exists for this warehouse.")
        item = spares.insert_shift(conn, warehouse_id, data)
        audit.record(conn, actor_id, "spares.shift_recorded", item["id"], {
            "warehouse_id": str(warehouse_id), "stopped_for_parts": data.stopped_for_parts,
        })
    return item


def report_backlog(shift_id, data, actor_id):
    with pool.connection() as conn:
        shift = spares.shift_by_id(conn, shift_id, lock=True)
        if shift is None:
            raise Problem(404, "shift_missing", "Shift was not found.")
        if not shift["stopped_for_parts"]:
            raise Problem(409, "not_stopped", "Only shifts stopped for missing parts have a backlog.")
        if shift["actual_failures"] is not None:
            if shift["actual_failures"] == data.actual_failures:
                return shift
            raise Problem(409, "backlog_finalized", "This shift already reported its backlog.")
        if data.actual_failures < shift["repaired"]:
            raise Problem(422, "invalid_backlog", "Actual failures cannot be below the repaired count.")
        item = spares.report_backlog(conn, shift_id, data.actual_failures)
        audit.record(conn, actor_id, "spares.backlog_reported", shift_id, {
            "actual_failures": data.actual_failures,
        })
    return item


# --------------------------------------------------------------------------- #
# Forecast
# --------------------------------------------------------------------------- #

def _state(conn):
    return spares.inventory_map(conn), spares.in_transit_map(conn)


def _compose(conn, record):
    inventory, transit = _state(conn)
    codes = spares.warehouse_codes(conn)
    warehouses = []
    for target in record["result"]["warehouses"]:
        warehouse_id = UUID(target["warehouse_id"])
        on_hand = inventory.get(warehouse_id, 0)
        in_transit = transit.get(warehouse_id, 0)
        warehouses.append({
            **target,
            "warehouse_code": codes.get(warehouse_id, "?"),
            "on_hand": on_hand,
            "in_transit": in_transit,
            # Open shortage for a new order: neither stock nor in-transit covers it.
            "gap": max(0, target["target"] - on_hand - in_transit),
        })
    return {
        "id": record["id"], "version": record["version"], "parameters": record["parameters"],
        "diagnostics": record["result"].get("diagnostics", {}), "warehouses": warehouses,
        "created_at": record["created_at"],
    }


def run_forecast(data, actor_id):
    with pool.connection() as conn:
        shifts = spares.all_shifts(conn)
        if not shifts:
            raise Problem(409, "no_shifts", "Record repair shifts before forecasting.")
        try:
            result = forecast.targets(shifts, data.regularization)
        except ValueError as error:
            raise Problem(422, "forecast_failed", str(error)) from None
        version = spares.next_forecast_version(conn)
        record = spares.insert_forecast(
            conn, version,
            {"regularization": data.regularization, "quantile": forecast.STOCK_QUANTILE},
            result, actor_id,
        )
        audit.record(conn, actor_id, "spares.forecast_created", record["id"], {"version": version})
        return _compose(conn, record)


def read_forecast(forecast_id=None):
    with pool.connection() as conn:
        record = spares.forecast_by_id(conn, forecast_id) if forecast_id else spares.latest_forecast(conn)
        if record is None:
            raise Problem(404, "forecast_missing", "No forecast has been produced.")
        return _compose(conn, record)


def list_forecasts(limit, offset):
    with pool.connection() as conn:
        return [
            {"id": row["id"], "version": row["version"], "parameters": row["parameters"],
             "diagnostics": row["result"].get("diagnostics", {}), "created_at": row["created_at"]}
            for row in spares.list_forecasts(conn, limit, offset)
        ]


def _forecast_for(conn, forecast_id):
    if forecast_id is not None:
        record = spares.forecast_by_id(conn, forecast_id)
        if record is None:
            raise Problem(404, "forecast_missing", "Forecast was not found.")
    else:
        record = spares.latest_forecast(conn)
        if record is None:
            raise Problem(409, "forecast_missing", "Produce a forecast before ordering.")
    targets = {UUID(item["warehouse_id"]): item for item in record["result"]["warehouses"]}
    return record, targets


def _gaps(targets, inventory, transit):
    return {
        warehouse_id: max(0, target["target"] - inventory.get(warehouse_id, 0) - transit.get(warehouse_id, 0))
        for warehouse_id, target in targets.items()
    }


def _snapshot(targets, inventory, transit, gaps):
    return [
        {
            "warehouse_id": str(warehouse_id), "target": target["target"],
            "on_hand": inventory.get(warehouse_id, 0), "in_transit": transit.get(warehouse_id, 0),
            "gap": gaps[warehouse_id],
        }
        for warehouse_id, target in sorted(targets.items(), key=lambda item: str(item[0]))
    ]


# --------------------------------------------------------------------------- #
# Orders
# --------------------------------------------------------------------------- #

def _reserve_order(conn):
    """Serialize order creation so concurrent confirmations cannot double-fill a gap."""
    conn.execute("SELECT pg_advisory_xact_lock(71832)")


def confirm_order(data, actor_id, request_key):
    """Accept the confirmed total; fill per-warehouse gaps from the latest forecast.

    Whatever the gaps cannot absorb stays unallocated for later reallocation.
    """
    with pool.connection() as conn:
        if request_key is not None and (existing := spares.order_by_request_key(conn, actor_id, request_key)):
            return _order_detail(conn, existing["id"])
        _reserve_order(conn)
        record, targets = _forecast_for(conn, None)
        inventory, transit = _state(conn)
        gaps = _gaps(targets, inventory, transit)
        remaining = data.total_quantity
        allocations = []
        for warehouse_id, gap in sorted(gaps.items(), key=lambda item: str(item[0])):
            if remaining <= 0:
                break
            take = min(gap, remaining)
            if take > 0:
                allocations.append((warehouse_id, take))
                remaining -= take
        basis = {
            "forecast_id": str(record["id"]), "forecast_version": record["version"],
            "note": data.note, "stock": _snapshot(targets, inventory, transit, gaps),
        }
        order = spares.insert_order(
            conn, OrderKind.CONFIRMED.value, data.total_quantity, remaining, basis, actor_id, request_key,
        )
        if order is None:
            existing = spares.order_by_request_key(conn, actor_id, request_key)
            return _order_detail(conn, existing["id"])
        for warehouse_id, quantity in allocations:
            spares.insert_line(conn, order["id"], warehouse_id, quantity)
        audit.record(conn, actor_id, "spares.order_confirmed", order["id"], {
            "total": data.total_quantity, "unallocated": remaining,
        })
        return _order_detail(conn, order["id"])


def requisition(data, actor_id, request_key):
    """Create a requisition covering only the gap left after on-hand and in-transit."""
    with pool.connection() as conn:
        if request_key is not None and (existing := spares.order_by_request_key(conn, actor_id, request_key)):
            return _order_detail(conn, existing["id"])
        _reserve_order(conn)
        record, targets = _forecast_for(conn, data.forecast_id)
        inventory, transit = _state(conn)
        gaps = _gaps(targets, inventory, transit)
        allocations = [(warehouse_id, gap) for warehouse_id, gap in
                       sorted(gaps.items(), key=lambda item: str(item[0])) if gap > 0]
        total = sum(quantity for _, quantity in allocations)
        if total == 0:
            raise Problem(409, "no_shortage", "On-hand and in-transit stock already cover every gap.")
        basis = {
            "forecast_id": str(record["id"]), "forecast_version": record["version"],
            "stock": _snapshot(targets, inventory, transit, gaps),
        }
        order = spares.insert_order(
            conn, OrderKind.REQUISITION.value, total, 0, basis, actor_id, request_key,
        )
        if order is None:
            existing = spares.order_by_request_key(conn, actor_id, request_key)
            return _order_detail(conn, existing["id"])
        for warehouse_id, quantity in allocations:
            spares.insert_line(conn, order["id"], warehouse_id, quantity)
        audit.record(conn, actor_id, "spares.requisition_created", order["id"], {"total": total})
        return _order_detail(conn, order["id"])


# --------------------------------------------------------------------------- #
# Reallocation and receipts
# --------------------------------------------------------------------------- #

def reallocate(order_id, data, actor_id, request_key):
    """Move undelivered quantity to a warehouse that has a gap.

    Undelivered lines of the chosen source (or the whole order) are consumed
    first; the order's unallocated pool covers the rest. The destination must be
    short of its stock target, and the move cannot exceed that shortfall. A new
    delivery line is created at the destination, so a receipt confirmed after
    this move lands at the new destination while anything received earlier is
    untouched.
    """
    with pool.connection() as conn:
        order = spares.order_by_id(conn, order_id, lock=True)
        if order is None:
            raise Problem(404, "order_missing", "Order was not found.")
        if request_key is not None and (existing := spares.move_by_key(conn, order_id, request_key)):
            return _move_detail(conn, existing)
        if not spares.warehouse_exists(conn, data.to_warehouse_id):
            raise Problem(404, "warehouse_missing", "Destination warehouse was not found.")
        if data.from_warehouse_id is not None and data.from_warehouse_id == data.to_warehouse_id:
            raise Problem(422, "same_warehouse", "Source and destination must differ.")
        _, targets = _forecast_for(conn, None)
        if data.to_warehouse_id not in targets:
            raise Problem(409, "no_gap", "Destination warehouse has no forecast target.")
        inventory, transit = _state(conn)
        room = max(0, targets[data.to_warehouse_id]["target"]
                   - inventory.get(data.to_warehouse_id, 0) - transit.get(data.to_warehouse_id, 0))
        if room <= 0:
            raise Problem(409, "no_gap", "Destination warehouse has no open gap.")
        if data.quantity > room:
            raise Problem(409, "gap_exceeded",
                          f"Destination gap is {room}; reallocate no more than that.")
        if data.from_warehouse_id is not None:
            if not spares.warehouse_exists(conn, data.from_warehouse_id):
                raise Problem(404, "warehouse_missing", "Source warehouse was not found.")
            lines = spares.open_lines(conn, warehouse_id=data.from_warehouse_id, order_id=order_id, lock=True)
        else:
            lines = spares.open_lines(conn, order_id=order_id, lock=True)
        remaining = data.quantity
        sources = []
        for line in lines:
            if remaining <= 0:
                break
            if line["warehouse_id"] == data.to_warehouse_id:
                continue
            take = min(remaining, line["quantity"] - line["received"])
            if take <= 0:
                continue
            if spares.reduce_line(conn, line["id"], take) is None:
                raise Problem(409, "concurrent_change", "The order changed while reallocating; retry.")
            sources.append({"line_id": str(line["id"]), "warehouse_id": str(line["warehouse_id"]), "quantity": take})
            remaining -= take
        if remaining > 0 and order["unallocated"] > 0:
            take = min(remaining, order["unallocated"])
            conn.execute("UPDATE spares_orders SET unallocated = unallocated - %s WHERE id=%s", (take, order_id))
            sources.append({"line_id": None, "warehouse_id": None, "quantity": take})
            remaining -= take
        if remaining > 0:
            raise Problem(409, "insufficient_undelivered",
                          "Not enough undelivered quantity is available to reallocate.")
        spares.insert_line(conn, order_id, data.to_warehouse_id, data.quantity, origin="reallocation")
        move = spares.insert_move(
            conn, order_id, data.from_warehouse_id, data.to_warehouse_id, data.quantity,
            sources, request_key, actor_id,
        )
        audit.record(conn, actor_id, "spares.reallocated", order_id, {
            "to": str(data.to_warehouse_id), "quantity": data.quantity,
        })
        return _move_detail(conn, move)


def receive(order_id, data, actor_id, request_key):
    """Apply a partial receipt to a destination's undelivered lines, idempotently."""
    with pool.connection() as conn:
        order = spares.order_by_id(conn, order_id, lock=True)
        if order is None:
            raise Problem(404, "order_missing", "Order was not found.")
        if request_key is not None and (existing := spares.receipt_by_key(conn, order_id, request_key)):
            return _receipt_detail(conn, existing)
        if not spares.warehouse_exists(conn, data.warehouse_id):
            raise Problem(404, "warehouse_missing", "Warehouse was not found.")
        lines = spares.open_lines(conn, warehouse_id=data.warehouse_id, order_id=order_id, lock=True)
        available = sum(line["quantity"] - line["received"] for line in lines)
        if available < data.quantity:
            raise Problem(409, "over_receipt",
                          "Receipt exceeds the undelivered quantity for that destination.")
        applied = []
        remaining = data.quantity
        for line in lines:
            if remaining <= 0:
                break
            take = min(remaining, line["quantity"] - line["received"])
            if take <= 0:
                continue
            if spares.receive_line(conn, line["id"], take) is None:
                raise Problem(409, "concurrent_change", "The order changed while receiving; retry.")
            spares.add_stock(conn, line["warehouse_id"], take)
            applied.append({"line_id": str(line["id"]), "warehouse_id": str(line["warehouse_id"]), "quantity": take})
            remaining -= take
        receipt = spares.insert_receipt(
            conn, order_id, data.warehouse_id, data.quantity, applied, request_key, actor_id,
        )
        audit.record(conn, actor_id, "spares.received", order_id, {
            "quantity": data.quantity, "destination": str(data.warehouse_id),
        })
        return _receipt_detail(conn, receipt)


# --------------------------------------------------------------------------- #
# Read models
# --------------------------------------------------------------------------- #

def _order_summary(conn, record):
    lines = spares.lines_for_order(conn, record["id"])
    return {
        "id": record["id"], "kind": record["kind"], "total_quantity": record["total_quantity"],
        "allocated": sum(line["quantity"] for line in lines),
        "unallocated": record["unallocated"],
        "received": sum(line["received"] for line in lines),
        "basis": record["basis"], "created_at": record["created_at"],
    }


def _order_detail(conn, order_id):
    record = spares.order_by_id(conn, order_id)
    if record is None:
        raise Problem(404, "order_missing", "Order was not found.")
    summary = _order_summary(conn, record)
    lines = [
        {**line, "in_transit": line["quantity"] - line["received"]}
        for line in spares.lines_for_order(conn, order_id)
    ]
    return {**summary, "lines": lines}


def _move_detail(conn, move):
    codes = spares.warehouse_codes(conn)
    return {
        "id": move["id"], "order_id": move["order_id"],
        "to_warehouse_id": move["to_warehouse"], "to_warehouse_code": codes.get(move["to_warehouse"]),
        "quantity": move["quantity"], "sources": move["sources"], "created_at": move["created_at"],
    }


def _receipt_detail(conn, receipt):
    codes = spares.warehouse_codes(conn)
    destination = receipt["warehouse_id"]
    return {
        "id": receipt["id"], "order_id": receipt["order_id"],
        "warehouse_id": destination, "warehouse_code": codes.get(destination),
        "quantity": receipt["quantity"], "applied": receipt["applied"], "created_at": receipt["created_at"],
    }


def read_order(order_id):
    with pool.connection() as conn:
        return _order_detail(conn, order_id)


def list_orders(limit, offset):
    with pool.connection() as conn:
        return [_order_summary(conn, row) for row in spares.list_orders(conn, limit, offset)]
