-- ============================================================
-- MIGRATION: Add multi-company support to existing schema
-- Run this in Supabase SQL Editor (instead of schema.sql)
-- Safe to run — uses IF NOT EXISTS / IF EXISTS everywhere
-- ============================================================

-- ---- 1. tally_sync_state: change single PK → composite PK ----

ALTER TABLE tally_sync_state
    ADD COLUMN IF NOT EXISTS company_name TEXT NOT NULL DEFAULT '';

-- Drop old single-column primary key and replace with composite
ALTER TABLE tally_sync_state
    DROP CONSTRAINT IF EXISTS tally_sync_state_pkey;

ALTER TABLE tally_sync_state
    ADD PRIMARY KEY (entity_type, company_name);

-- ---- 2. tally_sync_log: add company_name column ----

ALTER TABLE tally_sync_log
    ADD COLUMN IF NOT EXISTS company_name TEXT DEFAULT '';

-- ---- 3. Add company_name to all master tables ----

ALTER TABLE tally_groups          ADD COLUMN IF NOT EXISTS company_name TEXT NOT NULL DEFAULT '';
ALTER TABLE tally_ledgers         ADD COLUMN IF NOT EXISTS company_name TEXT NOT NULL DEFAULT '';
ALTER TABLE tally_stock_groups    ADD COLUMN IF NOT EXISTS company_name TEXT NOT NULL DEFAULT '';
ALTER TABLE tally_stock_categories ADD COLUMN IF NOT EXISTS company_name TEXT NOT NULL DEFAULT '';
ALTER TABLE tally_units           ADD COLUMN IF NOT EXISTS company_name TEXT NOT NULL DEFAULT '';
ALTER TABLE tally_godowns         ADD COLUMN IF NOT EXISTS company_name TEXT NOT NULL DEFAULT '';
ALTER TABLE tally_cost_categories ADD COLUMN IF NOT EXISTS company_name TEXT NOT NULL DEFAULT '';
ALTER TABLE tally_cost_centres    ADD COLUMN IF NOT EXISTS company_name TEXT NOT NULL DEFAULT '';
ALTER TABLE tally_stock_items     ADD COLUMN IF NOT EXISTS company_name TEXT NOT NULL DEFAULT '';
ALTER TABLE tally_voucher_types   ADD COLUMN IF NOT EXISTS company_name TEXT NOT NULL DEFAULT '';

-- tally_vouchers already had company_name — no change needed

-- ---- 4. Drop old single-column indexes, recreate as compound ----

DROP INDEX IF EXISTS idx_tally_ledgers_parent;
DROP INDEX IF EXISTS idx_tally_ledgers_alter_id;
DROP INDEX IF EXISTS idx_tally_stock_items_parent;
DROP INDEX IF EXISTS idx_tally_vouchers_date;
DROP INDEX IF EXISTS idx_tally_vouchers_type;
DROP INDEX IF EXISTS idx_tally_vouchers_party;
DROP INDEX IF EXISTS idx_tally_vouchers_alter_id;

CREATE INDEX IF NOT EXISTS idx_tally_groups_company       ON tally_groups(company_name);
CREATE INDEX IF NOT EXISTS idx_tally_ledgers_company      ON tally_ledgers(company_name);
CREATE INDEX IF NOT EXISTS idx_tally_ledgers_parent       ON tally_ledgers(company_name, parent);
CREATE INDEX IF NOT EXISTS idx_tally_ledgers_alter_id     ON tally_ledgers(company_name, alter_id);
CREATE INDEX IF NOT EXISTS idx_tally_stock_items_company  ON tally_stock_items(company_name);
CREATE INDEX IF NOT EXISTS idx_tally_godowns_company      ON tally_godowns(company_name);
CREATE INDEX IF NOT EXISTS idx_tally_vouchers_company     ON tally_vouchers(company_name);
CREATE INDEX IF NOT EXISTS idx_tally_vouchers_date        ON tally_vouchers(company_name, date);
CREATE INDEX IF NOT EXISTS idx_tally_vouchers_type        ON tally_vouchers(company_name, voucher_type);
CREATE INDEX IF NOT EXISTS idx_tally_vouchers_party       ON tally_vouchers(company_name, party_name);
CREATE INDEX IF NOT EXISTS idx_tally_vouchers_alter_id    ON tally_vouchers(company_name, alter_id);

-- ---- 5. Update analytics views to include company_name ----

DROP VIEW IF EXISTS tally_ledger_balances;
DROP VIEW IF EXISTS tally_voucher_summary;

CREATE VIEW tally_ledger_balances AS
SELECT
    l.company_name,
    l.name,
    l.parent,
    l.opening_balance,
    l.closing_balance,
    l.is_revenue,
    l.gst_registration_type,
    l.gstin,
    l.state,
    l.country,
    l.updated_at
FROM tally_ledgers l
WHERE l.is_deleted = FALSE;

CREATE VIEW tally_voucher_summary AS
SELECT
    v.company_name,
    v.guid,
    v.date,
    v.voucher_number,
    v.voucher_type,
    v.party_name,
    v.amount,
    v.narration,
    v.reference,
    v.is_optional,
    v.is_cancelled,
    COUNT(DISTINCT le.id) AS ledger_entry_count,
    COUNT(DISTINCT ie.id) AS inventory_entry_count
FROM tally_vouchers v
LEFT JOIN tally_voucher_ledger_entries le ON le.voucher_guid = v.guid
LEFT JOIN tally_voucher_inventory_entries ie ON ie.voucher_guid = v.guid
WHERE v.is_deleted = FALSE
GROUP BY v.company_name, v.guid, v.date, v.voucher_number, v.voucher_type,
         v.party_name, v.amount, v.narration, v.reference,
         v.is_optional, v.is_cancelled;

-- ---- Done ----
-- All existing data is preserved. company_name defaults to '' for old rows.
-- The sync agent will fill it in correctly on the next sync run.
