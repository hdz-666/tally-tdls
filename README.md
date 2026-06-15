# Tally Prime → Supabase Sync

Automatically syncs all Tally Prime data to a Supabase PostgreSQL database for analytics, dashboards, and charting — with no manual exports and no continuous monitoring.

---

## Architecture

```
Tally Prime (HTTP API :9000)
        │
        │  XML requests / responses
        ▼
Python Sync Agent  (localhost:5000)
        │
        ├── Receives real-time push events from TDL on every save/delete
        ├── Polls Tally every 5 minutes for any missed changes (AlterID)
        └── Full sync on startup
        │
        │  Supabase Python client
        ▼
Supabase PostgreSQL
        │
        └── Dashboards / Analytics / Charts
```

### Two-layer sync strategy

| Layer | Mechanism | Trigger |
|-------|-----------|---------|
| Real-time | TDL event hooks → POST to agent | Every time you save or delete in Tally |
| Safety net | Incremental poll (AlterID-based) | Every 5 minutes automatically |

The TDL hooks ensure near-instant sync. The polling catches anything the hooks might miss (e.g., bulk imports, Tally restarts).

---

## Files

```
tally-tdls/
├── TallySupabaseSync.tdl        ← Load this in Tally Prime
├── README.md                    ← This file
└── sync_agent/
    ├── config.json              ← Fill your credentials here
    ├── schema.sql               ← Run once in Supabase SQL Editor
    ├── requirements.txt         ← Python dependencies
    ├── tally_client.py          ← Tally HTTP XML API client
    ├── supabase_client.py       ← Supabase upsert + soft-delete
    ├── main.py                  ← Flask webhook server + scheduler
    ├── odbc_import.py           ← One-time historical bulk import via ODBC
    ├── install.bat              ← Run once to set up Python dependencies
    ├── start.bat                ← Run to start the sync agent
    └── odbc_import.bat          ← Run for initial historical import
```

---

## Data synced

### Masters
| Table | Description |
|-------|-------------|
| `tally_companies` | Company details |
| `tally_groups` | Account groups (Capital, Liabilities, etc.) |
| `tally_ledgers` | All ledger accounts with GST, bank, contact info |
| `tally_stock_groups` | Stock item groups |
| `tally_stock_categories` | Stock categories |
| `tally_stock_items` | Stock/inventory items with HSN, GST |
| `tally_units` | Units of measurement |
| `tally_godowns` | Warehouse / godown locations |
| `tally_cost_categories` | Cost categories |
| `tally_cost_centres` | Cost centres |
| `tally_voucher_types` | Voucher types (Sales, Purchase, etc.) |

### Transactions
| Table | Description |
|-------|-------------|
| `tally_vouchers` | Voucher headers (date, number, type, party, amount, narration) |
| `tally_voucher_ledger_entries` | Ledger entries inside each voucher (Dr/Cr lines) |
| `tally_voucher_inventory_entries` | Stock entries inside each voucher |

### System
| Table | Description |
|-------|-------------|
| `tally_sync_state` | Tracks last AlterID synced per entity type |
| `tally_sync_log` | Log of every sync run (start time, counts, errors) |

### Views (pre-built for analytics)
| View | Description |
|------|-------------|
| `tally_ledger_balances` | Active ledgers with opening/closing balances |
| `tally_voucher_summary` | Vouchers with entry counts |

---

## Setup

### Prerequisites
- Tally Prime Silver (production) or Tally Prime Education (testing)
- Python 3.10 or higher — [python.org](https://python.org)
- A Supabase project — [supabase.com](https://supabase.com)

---

### Step 1 — Install Python dependencies

Double-click `sync_agent\install.bat` and let it finish.

---

### Step 2 — Fill in config.json

Open `sync_agent\config.json` and update:

```json
{
  "tally": {
    "host": "localhost",
    "port": 9000,
    "companies": []
  },
  "supabase": {
    "url": "https://YOUR_PROJECT_REF.supabase.co",
    "service_role_key": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9..."
  },
  "sync_agent": {
    "port": 5000,
    "poll_interval_seconds": 300
  }
}
```

**`companies` field:**
- `[]` (empty) — auto-detect **all companies** open in Tally. This is the recommended setting.
- `["Padmawati Enterprises", "Other Co Ltd"]` — sync only the listed companies.
```

**Where to find your Supabase credentials:**
- Go to your Supabase project dashboard
- Settings → API
- Copy **Project URL** → paste as `url`
- Copy **service_role secret** (not the anon key) → paste as `service_role_key`

> Keep `service_role_key` private. It bypasses Row Level Security.

---

### Step 3 — Create the database schema

1. Open your Supabase project dashboard
2. Go to **SQL Editor → New Query**
3. Open `sync_agent\schema.sql`, copy the entire contents, paste and click **Run**

This creates all tables, indexes, views, and the sync state tracker.

---

### Step 4 — Load the TDL in Tally Prime

1. Open Tally Prime
2. `Gateway of Tally → F12 → Product & Features → TDL Configuration`
3. Add the full path to `TallySupabaseSync.tdl`, e.g.:
   ```
   C:\Users\Hardik\OneDrive\Desktop\padmawati enterprises\tally tdls\tally-tdls\TallySupabaseSync.tdl
   ```
4. Press Enter and restart Tally

After loading, you will see **"Supabase Sync"** in the Gateway of Tally menu.

---

### Step 5 — Historical import (first time only)

For all historical data (old vouchers, all masters since company creation):

1. In Tally: `Gateway → F12 → Connectivity → Client/Server Configuration`
   - Enable ODBC Server, set port to 9000
2. Install the Tally ODBC 32-bit driver from your Tally installation folder
3. Run `sync_agent\odbc_import.bat`

This does a one-time bulk import. It may take a few minutes depending on data volume.

> If ODBC fails due to 32/64-bit mismatch, skip this step — the next step will still import everything via the HTTP API (just slower for very large datasets).

---

### Step 6 — Start the sync agent

Double-click `sync_agent\start.bat` and keep the window open.

On startup it runs a full sync, then switches to incremental mode every 5 minutes.

**To verify it is working:**
Open your browser and go to `http://localhost:5000/health`

You should see:
```json
{
  "status": "ok",
  "tally_connected": true,
  "timestamp": "2026-06-15T10:00:00+00:00"
}
```

---

## How sync works day-to-day

| Action in Tally | What happens |
|-----------------|-------------|
| Save a voucher | TDL fires instantly → agent syncs that entity within seconds |
| Modify a ledger | TDL fires → ledger updated in Supabase immediately |
| Delete a godown | TDL captures GUID before deletion → Supabase marks `is_deleted = true` |
| Every 5 minutes | Agent checks AlterID for anything missed and syncs |
| Agent restarts | Full sync runs automatically on startup |

### Deletion strategy

Records are **never physically deleted** from Supabase. Instead, `is_deleted` is set to `true`. This preserves historical integrity for your analytics — you can always filter with `WHERE is_deleted = FALSE` in your queries and dashboards.

### Change detection

Every Tally object has an `AlterID` — a number that increases every time the object is modified. The agent tracks the highest AlterID it has seen per entity type in `tally_sync_state`. On each incremental sync it only fetches records with a higher AlterID, making polling very efficient.

---

## Running as a background service (optional)

To have the sync agent start automatically with Windows without keeping a terminal open:

```powershell
# Run once in an Admin PowerShell
pip install pywin32
python -m pip install pywin32

# Then register as a Windows service (using NSSM - Non-Sucking Service Manager)
# Download NSSM from https://nssm.cc
nssm install TallySupabaseSync "python" "C:\...\sync_agent\main.py"
nssm start TallySupabaseSync
```

Or add `start.bat` to Windows Task Scheduler with trigger "At log on".

---

## Testing with Tally Prime Education

The system works identically with Tally Prime Education. Just:
1. Set the correct `company` name in `config.json`
2. Load the TDL in your Education instance
3. Start the sync agent

Test the full cycle:
- Create a ledger → verify it appears in `tally_ledgers` in Supabase
- Modify it → verify `updated_at` changes and fields update
- Delete it → verify `is_deleted = true` in Supabase
- Create a voucher → verify it appears in `tally_vouchers` with its entries

Once validated on Education, deploy the same TDL and agent on your Silver production system.

---

## Endpoints

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/health` | GET | Check agent and Tally connectivity; lists all detected companies |
| `/sync/event` | POST | Receives TDL push events (called by TDL automatically) |
| `/sync/full` | POST | Trigger a full sync of all companies manually |
| `/sync/company/<name>` | POST | Trigger a full sync of one specific company |

---

## Troubleshooting

**Tally not connected (`tally_connected: false`)**
- Make sure Tally Prime is open with a company loaded
- Check that Tally's HTTP server is on port 9000 (default)
- Firewall may be blocking localhost:9000 — check Windows Defender settings

**TDL events not firing**
- Confirm the TDL file path is correct in Tally's TDL Configuration
- Restart Tally after loading the TDL
- The 5-minute poll will still keep data in sync even if hooks don't fire

**Supabase connection error**
- Double-check `url` and `service_role_key` in config.json
- Make sure you used the `service_role` key, not the `anon` key

**`ModuleNotFoundError` when starting agent**
- Run `install.bat` again
- Make sure you're using the same Python that has the packages installed

**Logs**
- Agent console output: visible in the `start.bat` window
- Log file: `sync_agent\sync_agent.log`
- Sync history: query `SELECT * FROM tally_sync_log ORDER BY started_at DESC` in Supabase
