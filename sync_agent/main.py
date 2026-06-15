"""
Tally → Supabase Sync Agent  (multi-company)
=============================================
• Discovers all companies from Tally automatically (or uses the list in config.json)
• Syncs every company independently with its own AlterID tracking
• Receives real-time push events from the TDL (POST /sync/event)
• Polls every N minutes for any missed changes

Run:  python main.py
"""

from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Dict

from apscheduler.schedulers.background import BackgroundScheduler
from flask import Flask, request, jsonify

from tally_client import TallyClient
from supabase_client import SupabaseSync

# ------------------------------------------------------------------
# Config & logging
# ------------------------------------------------------------------

_cfg_path = Path(__file__).parent / "config.json"
cfg = json.loads(_cfg_path.read_text(encoding="utf-8"))

_log_level = getattr(logging, cfg["sync_agent"].get("log_level", "INFO").upper(), logging.INFO)
logging.basicConfig(
    level=_log_level,
    format="%(asctime)s %(levelname)-8s %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(cfg["sync_agent"].get("log_file", "sync_agent.log"), encoding="utf-8"),
    ],
)
logger = logging.getLogger(__name__)

_tally_cfg = cfg["tally"]
_base_tally = TallyClient(host=_tally_cfg["host"], port=_tally_cfg["port"])

supa = SupabaseSync(
    url=cfg["supabase"]["url"],
    service_role_key=cfg["supabase"]["service_role_key"],
    batch_size=cfg["sync"].get("batch_size", 500),
)

_sync_lock = threading.Lock()

# ------------------------------------------------------------------
# Resolve which companies to sync
# ------------------------------------------------------------------

def get_companies_to_sync() -> List[str]:
    """
    Returns names of companies to sync.
    If config companies list is empty, auto-detect all from Tally.
    """
    configured: List[str] = _tally_cfg.get("companies", [])
    if configured:
        return configured

    try:
        all_cos = _base_tally.get_companies()
        names = [c["name"] for c in all_cos if c.get("name")]
        if names:
            logger.info("Auto-detected %d companies: %s", len(names), ", ".join(names))
            return names
    except Exception as exc:
        logger.error("Could not fetch company list from Tally: %s", exc)

    return []


def _client_for(company: str) -> TallyClient:
    return TallyClient(
        host=_tally_cfg["host"],
        port=_tally_cfg["port"],
        company=company,
    )


# ------------------------------------------------------------------
# Per-entity sync helper
# ------------------------------------------------------------------

MASTER_DEFS = [
    ("groups",           "get_groups",           "upsert_groups"),
    ("ledgers",          "get_ledgers",          "upsert_ledgers"),
    ("stock_groups",     "get_stock_groups",     "upsert_stock_groups"),
    ("stock_categories", "get_stock_categories", "upsert_stock_categories"),
    ("units",            "get_units",            "upsert_units"),
    ("godowns",          "get_godowns",          "upsert_godowns"),
    ("cost_categories",  "get_cost_categories",  "upsert_cost_categories"),
    ("cost_centres",     "get_cost_centres",     "upsert_cost_centres"),
    ("stock_items",      "get_stock_items",      "upsert_stock_items"),
    ("voucher_types",    "get_voucher_types",    "upsert_voucher_types"),
]


def _inject_company(records: List[Dict], company_name: str) -> List[Dict]:
    for r in records:
        r["company_name"] = company_name
    return records


def _sync_entity(
    entity: str,
    tally: TallyClient,
    fetcher_name: str,
    upserter_name: str,
    company: str,
    alter_id_from: int = 0,
) -> int:
    try:
        records = getattr(tally, fetcher_name)(alter_id_from=alter_id_from)
        if not records:
            return 0
        _inject_company(records, company)
        count = getattr(supa, upserter_name)(records)
        max_aid = max((r.get("alter_id", 0) or 0) for r in records)
        supa.set_last_alter_id(entity, max(alter_id_from, max_aid), count, company)
        logger.info("    %-22s  %d", entity, count)
        return count
    except Exception as exc:
        logger.error("    %-22s  FAILED: %s", entity, exc)
        return 0


def _sync_vouchers(tally: TallyClient, company: str, alter_id_from: int = 0) -> int:
    try:
        vouchers = tally.get_vouchers(alter_id_from=alter_id_from)
        if not vouchers:
            return 0
        _inject_company(vouchers, company)
        count = supa.upsert_vouchers(vouchers)
        max_aid = max((v.get("alter_id", 0) or 0) for v in vouchers)
        supa.set_last_alter_id("vouchers", max(alter_id_from, max_aid), count, company)
        logger.info("    %-22s  %d", "vouchers", count)
        return count
    except Exception as exc:
        logger.error("    %-22s  FAILED: %s", "vouchers", exc)
        return 0


# ------------------------------------------------------------------
# Sync one company
# ------------------------------------------------------------------

def _sync_company(company: str, incremental: bool = False) -> int:
    logger.info("  [%s] %s sync …", company, "incremental" if incremental else "full")
    tally = _client_for(company)
    total = 0

    if not incremental:
        try:
            cos = tally.get_companies()
            if cos:
                supa.upsert_companies(cos)
        except Exception as exc:
            logger.error("    %-22s  FAILED: %s", "companies", exc)

    for entity, fetcher, upserter in MASTER_DEFS:
        aid_from = supa.get_last_alter_id(entity, company) if incremental else 0
        total += _sync_entity(entity, tally, fetcher, upserter, company, aid_from)

    aid_from = supa.get_last_alter_id("vouchers", company) if incremental else 0
    total += _sync_vouchers(tally, company, aid_from)

    return total


# ------------------------------------------------------------------
# Full sync (all companies)
# ------------------------------------------------------------------

def full_sync() -> None:
    if not _sync_lock.acquire(blocking=False):
        logger.info("Sync already in progress — skipping")
        return
    log_id = supa.log_sync_start("full")
    total = 0
    try:
        logger.info("=" * 55)
        logger.info("FULL SYNC  %s", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        companies = get_companies_to_sync()
        if not companies:
            logger.warning("No companies found in Tally. Is Tally open?")
            return
        for co in companies:
            total += _sync_company(co, incremental=False)
        logger.info("FULL SYNC done — %d total records across %d companies", total, len(companies))
        supa.log_sync_done(log_id, upserted=total)
    except Exception as exc:
        logger.exception("Full sync crashed: %s", exc)
        supa.log_sync_done(log_id, error=str(exc))
    finally:
        _sync_lock.release()


# ------------------------------------------------------------------
# Incremental sync (all companies)
# ------------------------------------------------------------------

def incremental_sync() -> None:
    if not _sync_lock.acquire(blocking=False):
        return
    log_id = supa.log_sync_start("incremental")
    total = 0
    try:
        companies = get_companies_to_sync()
        if not companies:
            return
        for co in companies:
            total += _sync_company(co, incremental=True)
        if total:
            logger.info("Incremental sync — %d records updated", total)
        supa.log_sync_done(log_id, upserted=total)
    except Exception as exc:
        logger.exception("Incremental sync crashed: %s", exc)
        supa.log_sync_done(log_id, error=str(exc))
    finally:
        _sync_lock.release()


# ------------------------------------------------------------------
# Flask webhook  (receives events from TDL)
# ------------------------------------------------------------------

app = Flask(__name__)


@app.route("/sync/event", methods=["POST"])
def handle_event():
    data = request.get_json(silent=True) or {}
    entity_type = data.get("type", "")
    action      = data.get("action", "alter")
    guid        = data.get("guid", "")
    company     = data.get("company", "")

    logger.info("TDL event  action=%-8s type=%-14s company=%s  guid=%s",
                action, entity_type, company, guid)

    if action == "delete" and guid:
        threading.Thread(target=supa.delete_entity, args=(entity_type, guid), daemon=True).start()
    else:
        threading.Thread(target=incremental_sync, daemon=True).start()

    return jsonify({"status": "ok"}), 200


@app.route("/sync/full", methods=["POST"])
def trigger_full():
    threading.Thread(target=full_sync, daemon=True).start()
    return jsonify({"status": "full sync started"}), 202


@app.route("/sync/company/<path:company_name>", methods=["POST"])
def sync_one_company(company_name: str):
    """Sync a single named company on demand."""
    def _run():
        _sync_company(company_name, incremental=False)
    threading.Thread(target=_run, daemon=True).start()
    return jsonify({"status": f"syncing {company_name}"}), 202


@app.route("/health", methods=["GET"])
def health():
    tally_ok = _base_tally.ping()
    companies = get_companies_to_sync() if tally_ok else []
    return jsonify({
        "status": "ok",
        "tally_connected": tally_ok,
        "companies": companies,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    })


# ------------------------------------------------------------------
# Entry point
# ------------------------------------------------------------------

if __name__ == "__main__":
    port     = cfg["sync_agent"].get("port", 5000)
    poll_sec = cfg["sync_agent"].get("poll_interval_seconds", 300)

    logger.info("Tally → Supabase Sync Agent  port=%d  poll=%ds", port, poll_sec)

    threading.Thread(target=full_sync, daemon=True).start()

    scheduler = BackgroundScheduler()
    scheduler.add_job(incremental_sync, "interval", seconds=poll_sec, id="poll")
    scheduler.start()

    try:
        app.run(host="0.0.0.0", port=port, debug=False, use_reloader=False)
    finally:
        scheduler.shutdown()
