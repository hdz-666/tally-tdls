-- ============================================================
-- Tally → Supabase Schema  (multi-company)
-- Run this entire file in your Supabase SQL editor once.
-- ============================================================

-- Sync state — one row per (entity_type, company)
CREATE TABLE IF NOT EXISTS tally_sync_state (
    entity_type     TEXT NOT NULL,
    company_name    TEXT NOT NULL DEFAULT '',
    last_alter_id   BIGINT DEFAULT 0,
    last_synced_at  TIMESTAMPTZ DEFAULT NOW(),
    total_records   BIGINT DEFAULT 0,
    PRIMARY KEY (entity_type, company_name)
);

-- Sync log
CREATE TABLE IF NOT EXISTS tally_sync_log (
    id                  BIGSERIAL PRIMARY KEY,
    sync_type           TEXT NOT NULL,
    company_name        TEXT DEFAULT '',
    entity_type         TEXT,
    records_upserted    INTEGER DEFAULT 0,
    records_deleted     INTEGER DEFAULT 0,
    status              TEXT DEFAULT 'running',
    error_message       TEXT,
    started_at          TIMESTAMPTZ DEFAULT NOW(),
    completed_at        TIMESTAMPTZ
);

-- ---- MASTERS ----
-- All master tables carry company_name so dashboards can filter by company.
-- guid is still the PK — Tally generates globally unique GUIDs per object.

CREATE TABLE IF NOT EXISTS tally_companies (
    guid            TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    formal_name     TEXT,
    books_from      DATE,
    start_date      DATE,
    address         TEXT,
    state           TEXT,
    country         TEXT,
    pin_code        TEXT,
    phone           TEXT,
    email           TEXT,
    gstin           TEXT,
    pan_no          TEXT,
    is_deleted      BOOLEAN DEFAULT FALSE,
    created_at      TIMESTAMPTZ DEFAULT NOW(),
    updated_at      TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS tally_groups (
    guid                TEXT PRIMARY KEY,
    company_name        TEXT NOT NULL DEFAULT '',
    alter_id            BIGINT,
    name                TEXT NOT NULL,
    parent              TEXT,
    is_primary          BOOLEAN DEFAULT FALSE,
    is_revenue          BOOLEAN DEFAULT FALSE,
    affects_gross_profit BOOLEAN DEFAULT FALSE,
    is_deleted          BOOLEAN DEFAULT FALSE,
    alter_date          DATE,
    created_at          TIMESTAMPTZ DEFAULT NOW(),
    updated_at          TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS tally_ledgers (
    guid                    TEXT PRIMARY KEY,
    company_name            TEXT NOT NULL DEFAULT '',
    alter_id                BIGINT,
    name                    TEXT NOT NULL,
    parent                  TEXT,
    opening_balance         NUMERIC(20, 4) DEFAULT 0,
    closing_balance         NUMERIC(20, 4) DEFAULT 0,
    is_bill_wise_on         BOOLEAN DEFAULT FALSE,
    cost_centres_on         BOOLEAN DEFAULT FALSE,
    is_revenue              BOOLEAN DEFAULT FALSE,
    gst_registration_type   TEXT,
    gstin                   TEXT,
    email                   TEXT,
    mobile_no               TEXT,
    phone                   TEXT,
    address                 TEXT,
    state                   TEXT,
    country                 TEXT,
    pin_code                TEXT,
    currency_name           TEXT,
    bank_account_no         TEXT,
    ifsc_code               TEXT,
    is_deleted              BOOLEAN DEFAULT FALSE,
    alter_date              DATE,
    created_at              TIMESTAMPTZ DEFAULT NOW(),
    updated_at              TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS tally_stock_groups (
    guid            TEXT PRIMARY KEY,
    company_name    TEXT NOT NULL DEFAULT '',
    alter_id        BIGINT,
    name            TEXT NOT NULL,
    parent          TEXT,
    is_addable      BOOLEAN DEFAULT TRUE,
    is_deleted      BOOLEAN DEFAULT FALSE,
    alter_date      DATE,
    created_at      TIMESTAMPTZ DEFAULT NOW(),
    updated_at      TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS tally_stock_categories (
    guid            TEXT PRIMARY KEY,
    company_name    TEXT NOT NULL DEFAULT '',
    alter_id        BIGINT,
    name            TEXT NOT NULL,
    parent          TEXT,
    is_deleted      BOOLEAN DEFAULT FALSE,
    alter_date      DATE,
    created_at      TIMESTAMPTZ DEFAULT NOW(),
    updated_at      TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS tally_units (
    guid                TEXT PRIMARY KEY,
    company_name        TEXT NOT NULL DEFAULT '',
    alter_id            BIGINT,
    name                TEXT NOT NULL,
    formal_name         TEXT,
    is_simplex          BOOLEAN DEFAULT TRUE,
    base_units          TEXT,
    additional_units    TEXT,
    conversion          INTEGER DEFAULT 1,
    decimals            INTEGER DEFAULT 0,
    is_deleted          BOOLEAN DEFAULT FALSE,
    alter_date          DATE,
    created_at          TIMESTAMPTZ DEFAULT NOW(),
    updated_at          TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS tally_godowns (
    guid            TEXT PRIMARY KEY,
    company_name    TEXT NOT NULL DEFAULT '',
    alter_id        BIGINT,
    name            TEXT NOT NULL,
    parent          TEXT,
    address         TEXT,
    is_deleted      BOOLEAN DEFAULT FALSE,
    alter_date      DATE,
    created_at      TIMESTAMPTZ DEFAULT NOW(),
    updated_at      TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS tally_cost_categories (
    guid                    TEXT PRIMARY KEY,
    company_name            TEXT NOT NULL DEFAULT '',
    alter_id                BIGINT,
    name                    TEXT NOT NULL,
    allocate_revenue        BOOLEAN DEFAULT TRUE,
    allocate_non_revenue    BOOLEAN DEFAULT FALSE,
    is_deleted              BOOLEAN DEFAULT FALSE,
    alter_date              DATE,
    created_at              TIMESTAMPTZ DEFAULT NOW(),
    updated_at              TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS tally_cost_centres (
    guid            TEXT PRIMARY KEY,
    company_name    TEXT NOT NULL DEFAULT '',
    alter_id        BIGINT,
    name            TEXT NOT NULL,
    parent          TEXT,
    category        TEXT,
    email           TEXT,
    is_deleted      BOOLEAN DEFAULT FALSE,
    alter_date      DATE,
    created_at      TIMESTAMPTZ DEFAULT NOW(),
    updated_at      TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS tally_stock_items (
    guid                TEXT PRIMARY KEY,
    company_name        TEXT NOT NULL DEFAULT '',
    alter_id            BIGINT,
    name                TEXT NOT NULL,
    parent              TEXT,
    category            TEXT,
    base_units          TEXT,
    additional_units    TEXT,
    opening_quantity    NUMERIC(20, 4) DEFAULT 0,
    opening_rate        NUMERIC(20, 4) DEFAULT 0,
    opening_value       NUMERIC(20, 4) DEFAULT 0,
    gst_applicable      TEXT,
    taxability          TEXT,
    hsn_code            TEXT,
    hsn_description     TEXT,
    is_deleted          BOOLEAN DEFAULT FALSE,
    alter_date          DATE,
    created_at          TIMESTAMPTZ DEFAULT NOW(),
    updated_at          TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS tally_voucher_types (
    guid                TEXT PRIMARY KEY,
    company_name        TEXT NOT NULL DEFAULT '',
    alter_id            BIGINT,
    name                TEXT NOT NULL,
    parent              TEXT,
    numbering_method    TEXT,
    is_active           BOOLEAN DEFAULT TRUE,
    is_deleted          BOOLEAN DEFAULT FALSE,
    alter_date          DATE,
    created_at          TIMESTAMPTZ DEFAULT NOW(),
    updated_at          TIMESTAMPTZ DEFAULT NOW()
);

-- ---- TRANSACTIONS ----

CREATE TABLE IF NOT EXISTS tally_vouchers (
    guid            TEXT PRIMARY KEY,
    company_name    TEXT NOT NULL DEFAULT '',
    alter_id        BIGINT,
    date            DATE NOT NULL,
    voucher_number  TEXT,
    reference       TEXT,
    voucher_type    TEXT,
    party_name      TEXT,
    amount          NUMERIC(20, 4),
    narration       TEXT,
    is_optional     BOOLEAN DEFAULT FALSE,
    is_cancelled    BOOLEAN DEFAULT FALSE,
    is_deleted      BOOLEAN DEFAULT FALSE,
    alter_date      DATE,
    created_at      TIMESTAMPTZ DEFAULT NOW(),
    updated_at      TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS tally_voucher_ledger_entries (
    id                  BIGSERIAL PRIMARY KEY,
    voucher_guid        TEXT NOT NULL REFERENCES tally_vouchers(guid) ON DELETE CASCADE,
    ledger_name         TEXT NOT NULL,
    amount              NUMERIC(20, 4),
    is_deemed_positive  BOOLEAN DEFAULT TRUE,
    created_at          TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS tally_voucher_inventory_entries (
    id              BIGSERIAL PRIMARY KEY,
    voucher_guid    TEXT NOT NULL REFERENCES tally_vouchers(guid) ON DELETE CASCADE,
    stock_item_name TEXT NOT NULL,
    quantity        NUMERIC(20, 4),
    billed_qty      NUMERIC(20, 4),
    rate            NUMERIC(20, 4),
    amount          NUMERIC(20, 4),
    godown_name     TEXT,
    batch_name      TEXT,
    created_at      TIMESTAMPTZ DEFAULT NOW()
);

-- ---- INDEXES ----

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
CREATE INDEX IF NOT EXISTS idx_tally_vle_voucher          ON tally_voucher_ledger_entries(voucher_guid);
CREATE INDEX IF NOT EXISTS idx_tally_vie_voucher          ON tally_voucher_inventory_entries(voucher_guid);

-- ---- updated_at trigger ----

CREATE OR REPLACE FUNCTION tally_set_updated_at()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DO $$ DECLARE
    t TEXT;
BEGIN
    FOREACH t IN ARRAY ARRAY[
        'tally_companies','tally_groups','tally_ledgers',
        'tally_stock_groups','tally_stock_categories','tally_units',
        'tally_godowns','tally_cost_categories','tally_cost_centres',
        'tally_stock_items','tally_voucher_types','tally_vouchers'
    ] LOOP
        EXECUTE format('
            DROP TRIGGER IF EXISTS trg_%s_updated_at ON %s;
            CREATE TRIGGER trg_%s_updated_at
            BEFORE UPDATE ON %s
            FOR EACH ROW EXECUTE FUNCTION tally_set_updated_at();
        ', t, t, t, t);
    END LOOP;
END $$;

-- ---- ANALYTICS VIEWS ----

CREATE OR REPLACE VIEW tally_ledger_balances AS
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

CREATE OR REPLACE VIEW tally_voucher_summary AS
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
