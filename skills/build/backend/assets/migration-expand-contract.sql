-- Zero-Downtime PostgreSQL Expand-Contract Migration Starter (PG 12-18)
-- Validate before merge: python3 scripts/migration_lock_lint.py assets/migration-expand-contract.sql

-- =============================================================================
-- PHASE 1 (Release N): EXPAND — Additive, non-blocking schema changes
-- =============================================================================

BEGIN;
SET LOCAL lock_timeout = '2s';
SET LOCAL statement_timeout = '30s';

-- Constant default is instant metadata-only in PG 11+
ALTER TABLE orders
    ADD COLUMN IF NOT EXISTS fulfillment_state TEXT NOT NULL DEFAULT 'pending';

-- Computed/external values: add nullable first, backfill in small batches
ALTER TABLE orders
    ADD COLUMN IF NOT EXISTS external_ref TEXT;

ALTER TABLE orders
    ADD COLUMN IF NOT EXISTS customer_id UUID;

COMMIT;

-- =============================================================================
-- PHASE 2 (Outside Transaction): CONCURRENT INDEXES
-- Never wrap CREATE/DROP INDEX CONCURRENTLY inside BEGIN..COMMIT
-- =============================================================================

SET lock_timeout = '2s';
SET statement_timeout = '0';

CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_orders_tenant_created
    ON orders (tenant_id, created_at DESC, id DESC);

-- Full unique index (PostgreSQL treats NULLs as distinct by default, and UNIQUE USING INDEX requires a non-partial index)
CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS idx_orders_external_ref_uniq
    ON orders (tenant_id, external_ref);

-- =============================================================================
-- PHASE 3 (After batched backfill completes): NON-BLOCKING CONSTRAINTS
-- =============================================================================

BEGIN;
SET LOCAL lock_timeout = '2s';
SET LOCAL statement_timeout = '30s';

-- Attach UNIQUE constraint instantly using pre-built concurrent unique index
ALTER TABLE orders
    ADD CONSTRAINT uq_orders_tenant_external_ref
    UNIQUE USING INDEX idx_orders_external_ref_uniq;

-- Foreign key & CHECK added NOT VALID (instant metadata lock only)
ALTER TABLE orders
    ADD CONSTRAINT fk_orders_customer
    FOREIGN KEY (customer_id) REFERENCES customers (id) NOT VALID;

-- PG 12-17 non-blocking NOT NULL step 1: add CHECK NOT VALID
ALTER TABLE orders
    ADD CONSTRAINT chk_orders_external_ref_not_null
    CHECK (external_ref IS NOT NULL) NOT VALID;

COMMIT;

-- Validate constraints in separate transactions (acquires SHARE UPDATE EXCLUSIVE — does not block reads/writes)
BEGIN;
SET LOCAL lock_timeout = '2s';
SET LOCAL statement_timeout = '30s';

ALTER TABLE orders VALIDATE CONSTRAINT fk_orders_customer;
ALTER TABLE orders VALIDATE CONSTRAINT chk_orders_external_ref_not_null;

COMMIT;

-- PG 12-17 non-blocking NOT NULL step 2: SET NOT NULL skips full scan because CHECK is validated
BEGIN;
SET LOCAL lock_timeout = '2s';
SET LOCAL statement_timeout = '30s';

ALTER TABLE orders ALTER COLUMN external_ref SET NOT NULL;
ALTER TABLE orders DROP CONSTRAINT chk_orders_external_ref_not_null;

COMMIT;

-- Note (PG 18+ alternative — run ADD and VALIDATE in separate transactions):
--   SET LOCAL lock_timeout = '2s';
--   ALTER TABLE orders ADD CONSTRAINT orders_external_ref_not_null NOT NULL external_ref NOT VALID;
--   -- (separate transaction)
--   ALTER TABLE orders VALIDATE CONSTRAINT orders_external_ref_not_null;

-- =============================================================================
-- PHASE 4 (Release N+1 ONLY — after all live & canary pods stop reading old col):
-- Uncomment only after 100% rollout verification (coordinate with ship-ops):
--
-- BEGIN;
-- SET LOCAL lock_timeout = '2s';
-- SET LOCAL statement_timeout = '30s';
-- -- bstack:expand-contract-verified
-- ALTER TABLE orders DROP COLUMN IF EXISTS legacy_ref;
-- COMMIT;
-- =============================================================================
