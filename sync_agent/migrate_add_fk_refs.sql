-- ============================================================
-- MIGRATION: Add relational FK-style GUID columns
-- Run in Supabase SQL Editor after schema.sql / migrate_multi_company.sql
--
-- WHY nullable GUIDs instead of hard FK on name columns:
--   - Tally voucher XML exports ledger/stock names, not GUIDs.
--   - Hard FK on TEXT name would break if a master is renamed or deleted.
--   - Nullable GUID columns let us JOIN efficiently while tolerating gaps
--     (e.g. historical vouchers referencing a since-deleted ledger).
--   - resolve_tally_fk_refs() populates the GUIDs after each import run.
-- ============================================================

-- ---- 1. tally_vouchers: add FK guid columns ----

ALTER TABLE tally_vouchers
    ADD COLUMN IF NOT EXISTS party_ledger_guid  TEXT REFERENCES tally_ledgers(guid)       ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS voucher_type_guid  TEXT REFERENCES tally_voucher_types(guid) ON DELETE SET NULL;

-- ---- 2. tally_voucher_ledger_entries: add ledger FK guid column ----

ALTER TABLE tally_voucher_ledger_entries
    ADD COLUMN IF NOT EXISTS ledger_guid TEXT REFERENCES tally_ledgers(guid) ON DELETE SET NULL;

-- ---- 3. tally_voucher_inventory_entries: add stock item and godown FK guid columns ----

ALTER TABLE tally_voucher_inventory_entries
    ADD COLUMN IF NOT EXISTS stock_item_guid TEXT REFERENCES tally_stock_items(guid) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS godown_guid     TEXT REFERENCES tally_godowns(guid)     ON DELETE SET NULL;

-- ---- 4. Master hierarchy: add parent_guid columns ----

-- tally_ledgers.parent (text group name) → tally_groups.guid
ALTER TABLE tally_ledgers
    ADD COLUMN IF NOT EXISTS parent_guid TEXT REFERENCES tally_groups(guid) ON DELETE SET NULL;

-- tally_stock_items.parent (text stock group name) → tally_stock_groups.guid
ALTER TABLE tally_stock_items
    ADD COLUMN IF NOT EXISTS parent_guid TEXT REFERENCES tally_stock_groups(guid) ON DELETE SET NULL;

-- tally_groups.parent → self (primary groups have no parent)
ALTER TABLE tally_groups
    ADD COLUMN IF NOT EXISTS parent_guid TEXT REFERENCES tally_groups(guid) ON DELETE SET NULL;

-- tally_stock_groups.parent → self
ALTER TABLE tally_stock_groups
    ADD COLUMN IF NOT EXISTS parent_guid TEXT REFERENCES tally_stock_groups(guid) ON DELETE SET NULL;

-- tally_cost_centres.parent → self, category → tally_cost_categories
ALTER TABLE tally_cost_centres
    ADD COLUMN IF NOT EXISTS parent_guid   TEXT REFERENCES tally_cost_centres(guid)    ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS category_guid TEXT REFERENCES tally_cost_categories(guid) ON DELETE SET NULL;

-- tally_godowns.parent → self
ALTER TABLE tally_godowns
    ADD COLUMN IF NOT EXISTS parent_guid TEXT REFERENCES tally_godowns(guid) ON DELETE SET NULL;

-- ---- 5. Indexes on the new FK guid columns ----

CREATE INDEX IF NOT EXISTS idx_tally_vouchers_party_ledger_guid
    ON tally_vouchers(party_ledger_guid);
CREATE INDEX IF NOT EXISTS idx_tally_vouchers_voucher_type_guid
    ON tally_vouchers(voucher_type_guid);
CREATE INDEX IF NOT EXISTS idx_tally_vle_ledger_guid
    ON tally_voucher_ledger_entries(ledger_guid);
CREATE INDEX IF NOT EXISTS idx_tally_vie_stock_item_guid
    ON tally_voucher_inventory_entries(stock_item_guid);
CREATE INDEX IF NOT EXISTS idx_tally_ledgers_parent_guid
    ON tally_ledgers(parent_guid);
CREATE INDEX IF NOT EXISTS idx_tally_stock_items_parent_guid
    ON tally_stock_items(parent_guid);

-- ---- 6. FK resolution function ----
-- Called after each import run to resolve name → guid links.
-- Idempotent: only updates rows where the guid has changed.
-- Uses IS DISTINCT FROM to avoid no-op updates.

CREATE OR REPLACE FUNCTION resolve_tally_fk_refs(p_company_name TEXT)
RETURNS TABLE(resolved_entity TEXT, rows_updated BIGINT) AS $$
DECLARE
    v_count BIGINT;
BEGIN
    -- Ledger entries → ledger
    -- Note: updated table (vle) must NOT appear in FROM JOINs in PostgreSQL;
    -- use comma + WHERE instead.
    UPDATE tally_voucher_ledger_entries vle
    SET ledger_guid = l.guid
    FROM tally_ledgers l, tally_vouchers v
    WHERE vle.voucher_guid = v.guid
      AND v.company_name   = p_company_name
      AND l.company_name   = p_company_name
      AND vle.ledger_name  = l.name
      AND l.is_deleted     = FALSE
      AND vle.ledger_guid IS DISTINCT FROM l.guid;
    GET DIAGNOSTICS v_count = ROW_COUNT;
    resolved_entity := 'voucher_ledger_entries.ledger_guid';
    rows_updated    := v_count;
    RETURN NEXT;

    -- Inventory entries → stock item
    UPDATE tally_voucher_inventory_entries vie
    SET stock_item_guid = si.guid
    FROM tally_stock_items si, tally_vouchers v
    WHERE vie.voucher_guid    = v.guid
      AND v.company_name      = p_company_name
      AND si.company_name     = p_company_name
      AND vie.stock_item_name = si.name
      AND si.is_deleted       = FALSE
      AND vie.stock_item_guid IS DISTINCT FROM si.guid;
    GET DIAGNOSTICS v_count = ROW_COUNT;
    resolved_entity := 'voucher_inventory_entries.stock_item_guid';
    rows_updated    := v_count;
    RETURN NEXT;

    -- Inventory entries → godown
    UPDATE tally_voucher_inventory_entries vie
    SET godown_guid = gd.guid
    FROM tally_godowns gd, tally_vouchers v
    WHERE vie.voucher_guid = v.guid
      AND v.company_name   = p_company_name
      AND gd.company_name  = p_company_name
      AND vie.godown_name  = gd.name
      AND gd.is_deleted    = FALSE
      AND vie.godown_guid IS DISTINCT FROM gd.guid;
    GET DIAGNOSTICS v_count = ROW_COUNT;
    resolved_entity := 'voucher_inventory_entries.godown_guid';
    rows_updated    := v_count;
    RETURN NEXT;

    -- Voucher → party ledger
    UPDATE tally_vouchers v
    SET party_ledger_guid = l.guid
    FROM tally_ledgers l
    WHERE v.company_name         = p_company_name
      AND l.company_name         = p_company_name
      AND v.party_name           = l.name
      AND l.is_deleted           = FALSE
      AND v.party_ledger_guid IS DISTINCT FROM l.guid;
    GET DIAGNOSTICS v_count = ROW_COUNT;
    resolved_entity := 'vouchers.party_ledger_guid';
    rows_updated    := v_count;
    RETURN NEXT;

    -- Voucher → voucher type
    UPDATE tally_vouchers v
    SET voucher_type_guid = vt.guid
    FROM tally_voucher_types vt
    WHERE v.company_name          = p_company_name
      AND vt.company_name         = p_company_name
      AND v.voucher_type          = vt.name
      AND vt.is_deleted           = FALSE
      AND v.voucher_type_guid IS DISTINCT FROM vt.guid;
    GET DIAGNOSTICS v_count = ROW_COUNT;
    resolved_entity := 'vouchers.voucher_type_guid';
    rows_updated    := v_count;
    RETURN NEXT;

    -- Ledger → parent group
    UPDATE tally_ledgers l
    SET parent_guid = g.guid
    FROM tally_groups g
    WHERE l.company_name    = p_company_name
      AND g.company_name    = p_company_name
      AND l.parent          = g.name
      AND g.is_deleted      = FALSE
      AND l.parent_guid IS DISTINCT FROM g.guid;
    GET DIAGNOSTICS v_count = ROW_COUNT;
    resolved_entity := 'ledgers.parent_guid';
    rows_updated    := v_count;
    RETURN NEXT;

    -- Stock item → parent stock group
    UPDATE tally_stock_items si
    SET parent_guid = sg.guid
    FROM tally_stock_groups sg
    WHERE si.company_name   = p_company_name
      AND sg.company_name   = p_company_name
      AND si.parent         = sg.name
      AND sg.is_deleted     = FALSE
      AND si.parent_guid IS DISTINCT FROM sg.guid;
    GET DIAGNOSTICS v_count = ROW_COUNT;
    resolved_entity := 'stock_items.parent_guid';
    rows_updated    := v_count;
    RETURN NEXT;

    -- Group → parent group (self-referential)
    UPDATE tally_groups g
    SET parent_guid = pg.guid
    FROM tally_groups pg
    WHERE g.company_name    = p_company_name
      AND pg.company_name   = p_company_name
      AND g.parent          = pg.name
      AND pg.is_deleted     = FALSE
      AND g.parent_guid IS DISTINCT FROM pg.guid;
    GET DIAGNOSTICS v_count = ROW_COUNT;
    resolved_entity := 'groups.parent_guid';
    rows_updated    := v_count;
    RETURN NEXT;

    -- Stock group → parent stock group (self-referential)
    UPDATE tally_stock_groups sg
    SET parent_guid = psg.guid
    FROM tally_stock_groups psg
    WHERE sg.company_name    = p_company_name
      AND psg.company_name   = p_company_name
      AND sg.parent          = psg.name
      AND psg.is_deleted     = FALSE
      AND sg.parent_guid IS DISTINCT FROM psg.guid;
    GET DIAGNOSTICS v_count = ROW_COUNT;
    resolved_entity := 'stock_groups.parent_guid';
    rows_updated    := v_count;
    RETURN NEXT;

END;
$$ LANGUAGE plpgsql;

-- ---- 7. Enhanced analytics views (replace existing ones) ----

DROP VIEW IF EXISTS tally_voucher_summary;
DROP VIEW IF EXISTS tally_ledger_balances;

CREATE OR REPLACE VIEW tally_ledger_balances AS
SELECT
    l.guid,
    l.company_name,
    l.name,
    l.parent          AS parent_name,
    g.name            AS parent_group,
    g.is_revenue      AS group_is_revenue,
    l.opening_balance,
    l.closing_balance,
    l.is_revenue,
    l.gst_registration_type,
    l.gstin,
    l.state,
    l.country,
    l.updated_at
FROM tally_ledgers l
LEFT JOIN tally_groups g ON l.parent_guid = g.guid
WHERE l.is_deleted = FALSE;

CREATE OR REPLACE VIEW tally_voucher_summary AS
SELECT
    v.guid,
    v.company_name,
    v.date,
    v.voucher_number,
    v.voucher_type,
    vt.parent         AS voucher_type_category,
    v.party_name,
    pl.parent         AS party_ledger_group,
    v.amount,
    v.narration,
    v.reference,
    v.is_optional,
    v.is_cancelled,
    COUNT(DISTINCT le.id) AS ledger_entry_count,
    COUNT(DISTINCT ie.id) AS inventory_entry_count
FROM tally_vouchers v
LEFT JOIN tally_voucher_types          vt ON v.voucher_type_guid   = vt.guid
LEFT JOIN tally_ledgers                pl ON v.party_ledger_guid   = pl.guid
LEFT JOIN tally_voucher_ledger_entries le ON le.voucher_guid       = v.guid
LEFT JOIN tally_voucher_inventory_entries ie ON ie.voucher_guid    = v.guid
WHERE v.is_deleted = FALSE
GROUP BY v.guid, v.company_name, v.date, v.voucher_number, v.voucher_type,
         vt.parent, v.party_name, pl.parent, v.amount, v.narration,
         v.reference, v.is_optional, v.is_cancelled;

-- ---- Done ----
-- Run after applying this migration:
--   SELECT * FROM resolve_tally_fk_refs('Padmawati Enterprises');
-- This should be called after every import run via odbc_import.py or sync_agent.
