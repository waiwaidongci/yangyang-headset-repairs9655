from uuid import uuid4

from psycopg.types.json import Jsonb


WAREHOUSE = "w.id, w.code, w.name, i.on_hand, i.updated_at"


def warehouse_rows(conn, where="", args=(), order="w.code"):
    return conn.execute(
        f"""SELECT {WAREHOUSE}
        FROM spares_warehouses w JOIN spares_inventory i ON i.warehouse_id = w.id
        {where} ORDER BY {order}""", args,
    ).fetchall()


def warehouse_by_id(conn, warehouse_id, lock=False):
    suffix = " FOR UPDATE OF w, i" if lock else ""
    return conn.execute(
        f"""SELECT {WAREHOUSE}
        FROM spares_warehouses w JOIN spares_inventory i ON i.warehouse_id = w.id
        WHERE w.id=%s{suffix}""", (warehouse_id,),
    ).fetchone()


def warehouse_by_code(conn, code):
    return conn.execute("SELECT id, code, name FROM spares_warehouses WHERE code=%s", (code,)).fetchone()


def warehouse_exists(conn, warehouse_id):
    return conn.execute("SELECT 1 FROM spares_warehouses WHERE id=%s", (warehouse_id,)).fetchone() is not None


def create_warehouse(conn, code, name, on_hand):
    identifier = uuid4()
    conn.execute(
        "INSERT INTO spares_warehouses(id, code, name) VALUES (%s,%s,%s)", (identifier, code, name),
    )
    conn.execute(
        "INSERT INTO spares_inventory(warehouse_id, on_hand) VALUES (%s,%s)", (identifier, on_hand),
    )
    return warehouse_by_id(conn, identifier)


def add_stock(conn, warehouse_id, quantity):
    conn.execute(
        """INSERT INTO spares_inventory(warehouse_id, on_hand) VALUES (%s,%s)
        ON CONFLICT (warehouse_id) DO UPDATE
        SET on_hand = spares_inventory.on_hand + EXCLUDED.on_hand, updated_at=now()""",
        (warehouse_id, quantity),
    )


def inventory_map(conn):
    return {
        row["warehouse_id"]: row["on_hand"]
        for row in conn.execute("SELECT warehouse_id, on_hand FROM spares_inventory")
    }


def shift_columns():
    return (
        "id, warehouse_id, shift_key, shift_date, sessions, mean_age_days, wet_cleans, "
        "loan_hours, repaired, stopped_for_parts, actual_failures, backlog_reported_at, created_at"
    )


def insert_shift(conn, warehouse_id, data):
    return conn.execute(
        f"""INSERT INTO spares_shifts
        (id, warehouse_id, shift_key, shift_date, sessions, mean_age_days, wet_cleans,
         loan_hours, repaired, stopped_for_parts, actual_failures, backlog_reported_at)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
            CASE WHEN %s::int IS NULL THEN NULL ELSE now() END)
        RETURNING {shift_columns()}""",
        (uuid4(), warehouse_id, data.shift_key, data.shift_date, data.sessions, data.mean_age_days,
         data.wet_cleans, data.loan_hours, data.repaired, data.stopped_for_parts,
         data.actual_failures, data.actual_failures),
    ).fetchone()


def shift_by_id(conn, shift_id, lock=False):
    suffix = " FOR UPDATE" if lock else ""
    return conn.execute(
        f"SELECT {shift_columns()} FROM spares_shifts WHERE id=%s{suffix}", (shift_id,),
    ).fetchone()


def shifts_for_warehouse(conn, warehouse_id, limit, offset):
    return conn.execute(
        f"SELECT {shift_columns()} FROM spares_shifts WHERE warehouse_id=%s "
        "ORDER BY shift_date DESC, created_at DESC, shift_key DESC LIMIT %s OFFSET %s",
        (warehouse_id, limit, offset),
    ).fetchall()


def all_shifts(conn):
    return conn.execute(
        f"SELECT {shift_columns()} FROM spares_shifts ORDER BY warehouse_id, shift_date, created_at, shift_key"
    ).fetchall()


def report_backlog(conn, shift_id, actual_failures):
    return conn.execute(
        f"""UPDATE spares_shifts
        SET actual_failures=%s, backlog_reported_at=now()
        WHERE id=%s RETURNING {shift_columns()}""", (actual_failures, shift_id),
    ).fetchone()


def open_lines(conn, warehouse_id=None, order_id=None, lock=False):
    clauses = ["quantity > received"]
    args = []
    if warehouse_id is not None:
        clauses.append("warehouse_id=%s")
        args.append(warehouse_id)
    if order_id is not None:
        clauses.append("order_id=%s")
        args.append(order_id)
    suffix = " FOR UPDATE" if lock else ""
    return conn.execute(
        f"SELECT * FROM spares_lines WHERE {' AND '.join(clauses)} ORDER BY created_at, id{suffix}",
        args,
    ).fetchall()


def in_transit_map(conn):
    return {
        row["warehouse_id"]: row["quantity"]
        for row in conn.execute(
            "SELECT warehouse_id, SUM(quantity - received)::int AS quantity FROM spares_lines "
            "GROUP BY warehouse_id HAVING SUM(quantity - received) > 0"
        )
    }


def insert_line(conn, order_id, warehouse_id, quantity, origin="allocation"):
    return conn.execute(
        """INSERT INTO spares_lines(id, order_id, warehouse_id, quantity, received, origin)
        VALUES (%s,%s,%s,%s,0,%s) RETURNING *""",
        (uuid4(), order_id, warehouse_id, quantity, origin),
    ).fetchone()


def reduce_line(conn, line_id, quantity):
    return conn.execute(
        """UPDATE spares_lines SET quantity = quantity - %s
        WHERE id=%s AND quantity - received >= %s RETURNING *""",
        (quantity, line_id, quantity),
    ).fetchone()


def receive_line(conn, line_id, quantity):
    return conn.execute(
        """UPDATE spares_lines SET received = received + %s
        WHERE id=%s AND quantity - received >= %s RETURNING *""",
        (quantity, line_id, quantity),
    ).fetchone()


def next_forecast_version(conn):
    conn.execute("SELECT pg_advisory_xact_lock(71831)")
    return conn.execute("SELECT COALESCE(MAX(version),0)+1 AS version FROM spares_forecasts").fetchone()["version"]


def insert_forecast(conn, version, parameters, result, actor):
    return conn.execute(
        """INSERT INTO spares_forecasts(id, version, parameters, result, created_by)
        VALUES (%s,%s,%s,%s,%s) RETURNING id, version, parameters, result, created_at""",
        (uuid4(), version, Jsonb(parameters), Jsonb(result), actor),
    ).fetchone()


def forecast_by_id(conn, forecast_id):
    return conn.execute(
        "SELECT id, version, parameters, result, created_at FROM spares_forecasts WHERE id=%s",
        (forecast_id,),
    ).fetchone()


def latest_forecast(conn):
    return conn.execute(
        "SELECT id, version, parameters, result, created_at FROM spares_forecasts "
        "ORDER BY version DESC LIMIT 1"
    ).fetchone()


def list_forecasts(conn, limit, offset):
    return conn.execute(
        "SELECT id, version, parameters, result, created_at FROM spares_forecasts "
        "ORDER BY version DESC LIMIT %s OFFSET %s", (limit, offset),
    ).fetchall()


def insert_order(conn, kind, total, unallocated, basis, actor, request_key):
    return conn.execute(
        """INSERT INTO spares_orders
        (id, kind, total_quantity, unallocated, basis, created_by, request_key)
        VALUES (%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT (created_by, request_key) DO NOTHING
        RETURNING id, kind, total_quantity, unallocated, basis, created_at""",
        (uuid4(), kind, total, unallocated, Jsonb(basis), actor, request_key),
    ).fetchone()


def order_by_request_key(conn, actor, request_key):
    if request_key is None:
        return None
    return conn.execute(
        "SELECT id, kind, total_quantity, unallocated, basis, created_at FROM spares_orders "
        "WHERE created_by=%s AND request_key=%s", (actor, request_key),
    ).fetchone()


def order_by_id(conn, order_id, lock=False):
    suffix = " FOR UPDATE" if lock else ""
    return conn.execute(
        "SELECT id, kind, total_quantity, unallocated, basis, created_at FROM spares_orders "
        f"WHERE id=%s{suffix}", (order_id,),
    ).fetchone()


def list_orders(conn, limit, offset):
    return conn.execute(
        "SELECT id, kind, total_quantity, unallocated, basis, created_at FROM spares_orders "
        "ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s", (limit, offset),
    ).fetchall()


def lines_for_order(conn, order_id):
    return conn.execute(
        """SELECT l.id, l.warehouse_id, w.code AS warehouse_code, l.quantity, l.received, l.origin
        FROM spares_lines l JOIN spares_warehouses w ON w.id=l.warehouse_id
        WHERE l.order_id=%s ORDER BY l.created_at, l.id""", (order_id,),
    ).fetchall()


def receipt_by_key(conn, order_id, request_key):
    if request_key is None:
        return None
    return conn.execute(
        "SELECT id, order_id, warehouse_id, quantity, applied, created_at FROM spares_receipts "
        "WHERE order_id=%s AND request_key=%s", (order_id, request_key),
    ).fetchone()


def insert_receipt(conn, order_id, warehouse_id, quantity, applied, request_key, actor):
    return conn.execute(
        """INSERT INTO spares_receipts(id, order_id, warehouse_id, quantity, applied, request_key, actor)
        VALUES (%s,%s,%s,%s,%s,%s,%s)
        RETURNING id, order_id, warehouse_id, quantity, applied, created_at""",
        (uuid4(), order_id, warehouse_id, quantity, Jsonb(applied), request_key, actor),
    ).fetchone()


def move_by_key(conn, order_id, request_key):
    if request_key is None:
        return None
    return conn.execute(
        "SELECT id, order_id, to_warehouse, quantity, sources, created_at FROM spares_moves "
        "WHERE order_id=%s AND request_key=%s", (order_id, request_key),
    ).fetchone()


def insert_move(conn, order_id, from_warehouse, to_warehouse, quantity, sources, request_key, actor):
    return conn.execute(
        """INSERT INTO spares_moves(id, order_id, from_warehouse, to_warehouse, quantity, sources, request_key, actor)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
        RETURNING id, order_id, to_warehouse, quantity, sources, created_at""",
        (uuid4(), order_id, from_warehouse, to_warehouse, quantity, Jsonb(sources), request_key, actor),
    ).fetchone()


def warehouse_codes(conn):
    return {
        row["id"]: row["code"]
        for row in conn.execute("SELECT id, code FROM spares_warehouses")
    }
