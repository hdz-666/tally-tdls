-- ============================================================
-- MIGRATION: Inventory closing stock + godown tracking
-- Run in Supabase SQL Editor.
-- ============================================================

-- ---- 1. Add closing-stock columns to tally_stock_items ----
-- opening_* = quantity at start of financial year (from Tally master)
-- closing_* = current quantity (fetched live via ClosingBalance FETCH)

ALTER TABLE tally_stock_items
    ADD COLUMN IF NOT EXISTS closing_quantity NUMERIC(20, 4) DEFAULT 0,
    ADD COLUMN IF NOT EXISTS closing_rate     NUMERIC(20, 4) DEFAULT 0,
    ADD COLUMN IF NOT EXISTS closing_value    NUMERIC(20, 4) DEFAULT 0;

-- ---- 2. tally_godown_stock — current stock per item per godown ----
-- Populated from StockItem.BatchAllocations in each sync run.
-- Gives the answer to "where is this item right now?"

CREATE TABLE IF NOT EXISTS tally_godown_stock (
    company_name    TEXT NOT NULL DEFAULT '',
    stock_item_guid TEXT NOT NULL,
    stock_item_name TEXT NOT NULL,
    godown_name     TEXT NOT NULL DEFAULT 'Main Location',
    godown_guid     TEXT,
    quantity        NUMERIC(20, 4) DEFAULT 0,
    rate            NUMERIC(20, 4) DEFAULT 0,
    value           NUMERIC(20, 4) DEFAULT 0,
    synced_at       TIMESTAMPTZ DEFAULT NOW(),

    PRIMARY KEY (company_name, stock_item_guid, godown_name),

    FOREIGN KEY (stock_item_guid)
        REFERENCES tally_stock_items(guid) ON DELETE CASCADE,
    FOREIGN KEY (godown_guid)
        REFERENCES tally_godowns(guid) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_godown_stock_item
    ON tally_godown_stock(stock_item_guid);
CREATE INDEX IF NOT EXISTS idx_godown_stock_godown
    ON tally_godown_stock(godown_guid);
CREATE INDEX IF NOT EXISTS idx_godown_stock_company
    ON tally_godown_stock(company_name);

-- ---- 3. Resolve godown_guid after FK migration is also applied ----
-- Add to resolve_tally_fk_refs() or run standalone:

CREATE OR REPLACE FUNCTION resolve_godown_stock_fk(p_company_name TEXT)
RETURNS BIGINT AS $$
DECLARE v_count BIGINT;
BEGIN
    UPDATE tally_godown_stock gs
    SET godown_guid = gd.guid
    FROM tally_godowns gd
    WHERE gs.company_name = p_company_name
      AND gd.company_name = p_company_name
      AND gs.godown_name  = gd.name
      AND gd.is_deleted   = FALSE
      AND gs.godown_guid IS DISTINCT FROM gd.guid;
    GET DIAGNOSTICS v_count = ROW_COUNT;
    RETURN v_count;
END;
$$ LANGUAGE plpgsql;

-- ---- 4. View: all stock movements (inward + outward) ----
-- Answers "who ordered this item" and "who used/sold this item".
-- The voucher_type column tells you the direction:
--   Purchase / Receipt Note → inward (quantity positive = stock in)
--   Sales / Delivery Note   → outward (quantity positive = stock out)

CREATE OR REPLACE VIEW tally_stock_movements AS
SELECT
    vie.id,
    v.company_name,
    v.date,
    v.voucher_number,
    v.voucher_type,
    vt.parent              AS voucher_category,
    v.party_name,
    v.party_ledger_guid,
    pl.parent              AS party_ledger_group,
    vie.stock_item_name,
    vie.stock_item_guid,
    si.hsn_code,
    si.base_units,
    vie.quantity,
    vie.billed_qty,
    vie.rate,
    vie.amount,
    vie.godown_name,
    vie.godown_guid,
    v.narration,
    v.guid                 AS voucher_guid
FROM tally_voucher_inventory_entries vie
JOIN  tally_vouchers      v   ON vie.voucher_guid    = v.guid
LEFT JOIN tally_voucher_types vt  ON v.voucher_type_guid = vt.guid
LEFT JOIN tally_ledgers       pl  ON v.party_ledger_guid = pl.guid
LEFT JOIN tally_stock_items   si  ON vie.stock_item_guid = si.guid
WHERE v.is_deleted = FALSE
ORDER BY v.date DESC, v.voucher_number;

-- ---- 5. View: current godown stock with full details ----
-- Answers "where is stock X right now, how much, and what is it worth?"

CREATE OR REPLACE VIEW tally_godown_stock_detail AS
SELECT
    gs.company_name,
    gs.stock_item_name,
    gs.stock_item_guid,
    si.parent              AS item_group,
    si.base_units,
    si.hsn_code,
    si.taxability,
    gs.godown_name,
    gs.godown_guid,
    gd.parent              AS godown_parent,
    gs.quantity,
    gs.rate,
    gs.value,
    si.closing_quantity    AS total_closing_qty,
    si.closing_value       AS total_closing_value,
    gs.synced_at
FROM tally_godown_stock gs
LEFT JOIN tally_stock_items si ON gs.stock_item_guid = si.guid
LEFT JOIN tally_godowns     gd ON gs.godown_guid     = gd.guid
WHERE gs.quantity != 0
ORDER BY gs.company_name, gs.godown_name, gs.stock_item_name;

-- ---- 6. View: stock item with purchase and sales summary ----
-- Answers "how much of this item has been ordered vs sold in total?"

CREATE OR REPLACE VIEW tally_stock_item_summary AS
SELECT
    si.guid,
    si.company_name,
    si.name,
    si.parent              AS item_group,
    si.base_units,
    si.hsn_code,
    si.closing_quantity    AS current_qty,
    si.closing_value       AS current_value,
    COALESCE(pur.total_qty,  0) AS total_purchased_qty,
    COALESCE(pur.total_val,  0) AS total_purchased_value,
    COALESCE(sal.total_qty,  0) AS total_sold_qty,
    COALESCE(sal.total_val,  0) AS total_sold_value,
    si.updated_at
FROM tally_stock_items si
LEFT JOIN (
    SELECT
        vie.stock_item_guid,
        v.company_name,
        SUM(vie.quantity) AS total_qty,
        SUM(ABS(vie.amount)) AS total_val
    FROM tally_voucher_inventory_entries vie
    JOIN tally_vouchers v ON vie.voucher_guid = v.guid
    JOIN tally_voucher_types vt ON v.voucher_type_guid = vt.guid
    WHERE vt.parent = 'Purchase'
      AND v.is_deleted = FALSE
    GROUP BY vie.stock_item_guid, v.company_name
) pur ON pur.stock_item_guid = si.guid
      AND pur.company_name   = si.company_name
LEFT JOIN (
    SELECT
        vie.stock_item_guid,
        v.company_name,
        SUM(vie.quantity) AS total_qty,
        SUM(ABS(vie.amount)) AS total_val
    FROM tally_voucher_inventory_entries vie
    JOIN tally_vouchers v ON vie.voucher_guid = v.guid
    JOIN tally_voucher_types vt ON v.voucher_type_guid = vt.guid
    WHERE vt.parent = 'Sales'
      AND v.is_deleted = FALSE
    GROUP BY vie.stock_item_guid, v.company_name
) sal ON sal.stock_item_guid = si.guid
      AND sal.company_name   = si.company_name
WHERE si.is_deleted = FALSE;

-- ---- Done ----
-- After applying, run a full import:
--   python odbc_import.py
-- Then call:
--   SELECT resolve_godown_stock_fk('Padmawati Enterprises');
-- to link godown_guid from godown names.
