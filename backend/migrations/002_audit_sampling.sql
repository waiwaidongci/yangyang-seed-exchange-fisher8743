-- Proxy-verdict audit sampling: per-desk shift probabilities, blind recheck
-- slips, complaints, and a single ordered confirmation log for views/receipts.
--
-- The proxy decision (代判) is recorded once per label together with the desk
-- probability fixed when the shift opened. A blind recheck slip and a complaint
-- may both exist for the same label. Whether an assigned reviewer already saw
-- the proxy verdict is decided by confirmation order in audit_confirmations,
-- never by wall-clock time or request arrival order.

CREATE SEQUENCE audit_confirmation_seq;

CREATE TABLE audit_shifts (
    id uuid PRIMARY KEY,
    desk text NOT NULL CHECK (char_length(desk) BETWEEN 1 AND 32),
    -- Probability fixed when the shift opens; 0 <= p <= 1.
    sampling_rate double precision NOT NULL CHECK (sampling_rate >= 0 AND sampling_rate <= 1),
    -- Deterministic draw seed so a shift can be replayed exactly.
    draw_seed bigint NOT NULL,
    opened_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    opened_by uuid NOT NULL REFERENCES users(id)
);

CREATE INDEX audit_shifts_desk ON audit_shifts (desk, opened_at DESC);

CREATE TABLE audit_items (
    id uuid PRIMARY KEY,
    shift_id uuid NOT NULL REFERENCES audit_shifts(id),
    item_ref text NOT NULL CHECK (char_length(item_ref) BETWEEN 1 AND 64),
    -- Verdict the desk acted on: release (放行) or rewrite (返写).
    proxy_verdict text NOT NULL CHECK (proxy_verdict IN ('release','rewrite')),
    -- The shift probability is frozen onto each item so a later shift cannot
    -- silently change the inverse-probability weight of a decided label.
    sampling_rate double precision NOT NULL CHECK (sampling_rate >= 0 AND sampling_rate <= 1),
    sampled boolean NOT NULL,
    sampled_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (shift_id, item_ref)
);

CREATE INDEX audit_items_shift ON audit_items (shift_id, proxy_verdict);

CREATE TABLE audit_slips (
    id uuid PRIMARY KEY,
    item_id uuid NOT NULL REFERENCES audit_items(id),
    kind text NOT NULL CHECK (kind IN ('blind','complaint')),
    -- A blind slip is drawn from the proxy verdict it validates; a complaint
    -- carries the proxy verdict it disputes.
    stratum text NOT NULL CHECK (stratum IN ('release','rewrite')),
    status text NOT NULL DEFAULT 'open' CHECK (status IN ('open','settled')),
    -- NULL means unassigned: a blind slip waiting for a reviewer, including one
    -- that lost its reviewer after a collision.
    reviewer_id uuid REFERENCES users(id),
    sampling_rate double precision,
    weight double precision,
    reassignments integer NOT NULL DEFAULT 0 CHECK (reassignments >= 0),
    outcome text CHECK (outcome IN ('release','rewrite')),
    settled_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    -- Only probability-sampled blind slips carry a weight.
    CHECK ((kind = 'blind') = (sampling_rate IS NOT NULL AND weight IS NOT NULL)),
    CHECK (kind = 'complaint' OR weight > 0),
    CHECK ((status = 'settled') = (settled_at IS NOT NULL AND outcome IS NOT NULL)),
    CHECK (outcome IS NULL OR (status = 'settled'))
);

CREATE UNIQUE INDEX audit_one_blind_per_item ON audit_slips (item_id) WHERE kind = 'blind';
CREATE UNIQUE INDEX audit_one_complaint_per_item ON audit_slips (item_id) WHERE kind = 'complaint';
CREATE INDEX audit_slips_open ON audit_slips (status, kind) WHERE status = 'open';
CREATE INDEX audit_slips_reviewer ON audit_slips (reviewer_id, status) WHERE status = 'open';

-- One ordered log for both "confirm I viewed the proxy verdict" and "confirm I
-- returned the receipt". The identity column is the confirmation order used to
-- decide exposure under concurrency.
CREATE TABLE audit_confirmations (
    id bigint PRIMARY KEY DEFAULT nextval('audit_confirmation_seq'),
    kind text NOT NULL CHECK (kind IN ('view','receipt')),
    item_id uuid NOT NULL REFERENCES audit_items(id),
    slip_id uuid REFERENCES audit_slips(id),
    reviewer_id uuid NOT NULL REFERENCES users(id),
    source text CHECK (source IS NULL OR source IN ('complaint','manual')),
    -- Idempotency for retries. A repeated key never counts a second time.
    client_key text CHECK (client_key IS NULL OR char_length(client_key) BETWEEN 1 AND 96),
    outcome text CHECK (outcome IN ('release','rewrite')),
    -- Receipt classification: whether the reviewer had confirmed seeing the
    -- verdict earlier in the confirmation log. NULL for views.
    saw_proxy_verdict boolean,
    -- A compromised blind receipt is logged but never settles the slip.
    accepted boolean,
    confirmed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK (kind = 'view' OR (slip_id IS NOT NULL AND outcome IS NOT NULL AND accepted IS NOT NULL)),
    CHECK (kind <> 'view' OR (slip_id IS NULL AND outcome IS NULL AND accepted IS NULL))
);

CREATE UNIQUE INDEX audit_view_key ON audit_confirmations (item_id, reviewer_id, client_key)
    WHERE kind = 'view' AND client_key IS NOT NULL;
CREATE UNIQUE INDEX audit_complaint_view ON audit_confirmations (item_id, reviewer_id)
    WHERE kind = 'view' AND source = 'complaint';
CREATE UNIQUE INDEX audit_receipt_key ON audit_confirmations (slip_id, client_key)
    WHERE kind = 'receipt' AND client_key IS NOT NULL;
CREATE INDEX audit_confirmation_item ON audit_confirmations (item_id, reviewer_id, kind, id);
CREATE INDEX audit_confirmation_slip ON audit_confirmations (slip_id, id);
