CREATE TABLE IF NOT EXISTS actors (
    id UUID PRIMARY KEY, role TEXT NOT NULL CHECK(role IN ('customer','restaurant','rider','admin')),
    capacity INT NOT NULL DEFAULT 2 CHECK(capacity BETWEEN 1 AND 10),
    load INT NOT NULL DEFAULT 0 CHECK(load >= 0 AND load <= capacity),
    lat DOUBLE PRECISION NOT NULL, lng DOUBLE PRECISION NOT NULL
);
CREATE TABLE IF NOT EXISTS orders (
    id UUID PRIMARY KEY, customer_id UUID NOT NULL REFERENCES actors(id),
    restaurant_id UUID NOT NULL REFERENCES actors(id), rider_id UUID REFERENCES actors(id),
    status TEXT NOT NULL DEFAULT 'PLACED' CHECK(status IN
      ('PLACED','ACCEPTED','READY','PICKED_UP','DELIVERED','CANCELLED')),
    total INT NOT NULL CHECK(total > 0), paid BOOLEAN NOT NULL DEFAULT FALSE,
    drop_lat DOUBLE PRECISION NOT NULL, drop_lng DOUBLE PRECISION NOT NULL,
    idempotency_key TEXT NOT NULL, request_hash TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    ready_at TIMESTAMPTZ, promised_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()+interval '30 minutes',
    UNIQUE(customer_id, idempotency_key)
);
CREATE INDEX IF NOT EXISTS orders_rider ON orders(rider_id) WHERE status IN ('READY','PICKED_UP');
CREATE TABLE IF NOT EXISTS offers (
    id UUID PRIMARY KEY, order_id UUID NOT NULL REFERENCES orders(id),
    rider_id UUID NOT NULL REFERENCES actors(id),
    status TEXT NOT NULL CHECK(status IN ('PENDING','ACCEPTED','EXPIRED','CANCELLED','COMPLETED')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(), expires_at TIMESTAMPTZ NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS one_live_offer ON offers(order_id) WHERE status IN ('PENDING','ACCEPTED');
CREATE INDEX IF NOT EXISTS rider_offers ON offers(rider_id, status);
CREATE INDEX IF NOT EXISTS order_offer_history ON offers(order_id, created_at);
CREATE TABLE IF NOT EXISTS dispatch_jobs (
    order_id UUID PRIMARY KEY REFERENCES orders(id),
    available_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(), attempts INT NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS dispatch_due ON dispatch_jobs(available_at);
CREATE TABLE IF NOT EXISTS payment_events (
    id TEXT PRIMARY KEY, order_id UUID NOT NULL REFERENCES orders(id),
    body_hash TEXT NOT NULL, received_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE IF NOT EXISTS order_events (
    id BIGSERIAL PRIMARY KEY, order_id UUID NOT NULL REFERENCES orders(id),
    kind TEXT NOT NULL, data JSONB NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX IF NOT EXISTS order_event_cursor ON order_events(order_id,id);
