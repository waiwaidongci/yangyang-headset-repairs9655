-- Spare-parts replenishment ledger.
--
-- Repair shifts are observed per warehouse. A shift stopped for missing parts
-- reports only a lower bound (`repaired`) until its backlog is fully reported;
-- then `actual_failures` holds the real count for that same shift and the
-- forecast is recomputed from the reported figure.
--
-- Procurement is a confirmed total that may exceed its per-warehouse
-- allocation; `unallocated` holds the rest. Undelivered quantity can be
-- reallocated to warehouses with a gap, partial receipts are idempotent, and a
-- forecast snapshot is kept with every order for read-back.

CREATE TABLE spares_warehouses (
    id uuid PRIMARY KEY,
    code text NOT NULL UNIQUE CHECK (code ~ '^[A-Za-z0-9._-]{2,32}$'),
    name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 120),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE spares_inventory (
    warehouse_id uuid PRIMARY KEY REFERENCES spares_warehouses(id) ON DELETE CASCADE,
    on_hand integer NOT NULL DEFAULT 0 CHECK (on_hand >= 0),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE spares_shifts (
    id uuid PRIMARY KEY,
    warehouse_id uuid NOT NULL REFERENCES spares_warehouses(id) ON DELETE CASCADE,
    shift_key text NOT NULL CHECK (shift_key ~ '^[A-Za-z0-9._-]{1,48}$'),
    shift_date date NOT NULL,
    sessions double precision NOT NULL CHECK (sessions BETWEEN 1 AND 250),
    mean_age_days double precision NOT NULL CHECK (mean_age_days BETWEEN 1 AND 1500),
    wet_cleans double precision NOT NULL CHECK (wet_cleans BETWEEN 0 AND 80),
    loan_hours double precision NOT NULL CHECK (loan_hours BETWEEN 1 AND 2000),
    repaired integer NOT NULL CHECK (repaired BETWEEN 0 AND 100),
    stopped_for_parts boolean NOT NULL DEFAULT false,
    actual_failures integer CHECK (actual_failures BETWEEN 0 AND 100),
    backlog_reported_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (warehouse_id, shift_key),
    CHECK (actual_failures IS NULL OR actual_failures >= repaired),
    CHECK ((actual_failures IS NULL) = (backlog_reported_at IS NULL))
);
CREATE INDEX spares_shifts_recent ON spares_shifts (warehouse_id, shift_date DESC, created_at DESC);
CREATE INDEX spares_shifts_pending ON spares_shifts (warehouse_id) WHERE actual_failures IS NULL;

CREATE TABLE spares_forecasts (
    id uuid PRIMARY KEY,
    version integer NOT NULL UNIQUE CHECK (version >= 1),
    parameters jsonb NOT NULL CHECK (jsonb_typeof(parameters) = 'object'),
    result jsonb NOT NULL CHECK (jsonb_typeof(result) = 'object'),
    created_by uuid REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX spares_forecasts_recent ON spares_forecasts (version DESC);

CREATE TABLE spares_orders (
    id uuid PRIMARY KEY,
    kind text NOT NULL CHECK (kind IN ('confirmed','requisition')),
    total_quantity integer NOT NULL CHECK (total_quantity >= 0),
    unallocated integer NOT NULL CHECK (unallocated >= 0),
    basis jsonb NOT NULL CHECK (jsonb_typeof(basis) = 'object'),
    request_key text,
    created_by uuid REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (created_by, request_key),
    CHECK (unallocated <= total_quantity)
);
CREATE INDEX spares_orders_recent ON spares_orders (created_at DESC, id DESC);

CREATE TABLE spares_lines (
    id uuid PRIMARY KEY,
    order_id uuid NOT NULL REFERENCES spares_orders(id) ON DELETE CASCADE,
    warehouse_id uuid NOT NULL REFERENCES spares_warehouses(id),
    quantity integer NOT NULL CHECK (quantity >= 0),
    received integer NOT NULL DEFAULT 0 CHECK (received >= 0 AND received <= quantity),
    origin text NOT NULL DEFAULT 'allocation' CHECK (origin IN ('allocation','reallocation')),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX spares_lines_order ON spares_lines (order_id, created_at, id);
CREATE INDEX spares_lines_open ON spares_lines (warehouse_id, order_id, created_at) WHERE quantity > received;

CREATE TABLE spares_receipts (
    id uuid PRIMARY KEY,
    order_id uuid NOT NULL REFERENCES spares_orders(id) ON DELETE CASCADE,
    warehouse_id uuid NOT NULL REFERENCES spares_warehouses(id),
    quantity integer NOT NULL CHECK (quantity > 0),
    applied jsonb NOT NULL CHECK (jsonb_typeof(applied) = 'array'),
    request_key text CHECK (request_key IS NULL OR char_length(request_key) BETWEEN 1 AND 96),
    actor uuid REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (order_id, request_key)
);
CREATE INDEX spares_receipts_recent ON spares_receipts (created_at DESC, id DESC);

CREATE TABLE spares_moves (
    id uuid PRIMARY KEY,
    order_id uuid NOT NULL REFERENCES spares_orders(id) ON DELETE CASCADE,
    from_warehouse uuid REFERENCES spares_warehouses(id),
    to_warehouse uuid NOT NULL REFERENCES spares_warehouses(id),
    quantity integer NOT NULL CHECK (quantity > 0),
    sources jsonb NOT NULL CHECK (jsonb_typeof(sources) = 'array'),
    request_key text CHECK (request_key IS NULL OR char_length(request_key) BETWEEN 1 AND 96),
    actor uuid REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (order_id, request_key),
    CHECK (from_warehouse IS NULL OR from_warehouse <> to_warehouse)
);
CREATE INDEX spares_moves_recent ON spares_moves (created_at DESC, id DESC);
