"""
Historical bulk import — imports all Tally data into Supabase via HTTP XML API.

TallyPrime's built-in ODBC does not reliably expose all collections
(Voucher table errors, 0 records returned for masters without company context),
so this script uses the same HTTP XML API that the sync agent uses.

Run:  python odbc_import.py
      python odbc_import.py --skip-vouchers     (masters only)
      python odbc_import.py --only-vouchers      (vouchers only)
      python odbc_import.py --from 20220401 --to 20250331  (custom voucher range)
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any, List

from tally_client import TallyClient
from supabase_client import SupabaseSync

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-8s %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler("odbc_import.log", encoding="utf-8"),
    ],
)
logger = logging.getLogger(__name__)

cfg = json.loads((Path(__file__).parent / "config.json").read_text(encoding="utf-8"))

supa = SupabaseSync(
    url=cfg["supabase"]["url"],
    service_role_key=cfg["supabase"]["service_role_key"],
    batch_size=cfg["sync"].get("batch_size", 500),
)


# ------------------------------------------------------------------
# Company detection
# ------------------------------------------------------------------

def _get_companies() -> List[str]:
    """Return configured companies from config.json."""
    companies: List[str] = cfg["tally"].get("companies", [])
    if not companies:
        logger.error(
            "No companies configured. "
            "Add the company name(s) to config.json under tally.companies, e.g.:\n"
            '  "tally": { "companies": ["Padmawati Enterprises"] }'
        )
    return companies


# ------------------------------------------------------------------
# Masters — all entity types in one pass per company
# ------------------------------------------------------------------

def import_masters() -> None:
    companies = _get_companies()
    if not companies:
        return

    host: str = cfg["tally"]["host"]
    port: int = cfg["tally"]["port"]

    for company in companies:
        logger.info("Importing masters for: %s", company)
        client = TallyClient(host, port, company)

        simple_steps: List[Any] = [
            ("Groups",           client.get_groups,
             supa.upsert_groups),
            ("Ledgers",          client.get_ledgers,
             supa.upsert_ledgers),
            ("Stock Groups",     client.get_stock_groups,
             supa.upsert_stock_groups),
            ("Stock Categories", client.get_stock_categories,
             supa.upsert_stock_categories),
            ("Units",            client.get_units,
             supa.upsert_units),
            ("Godowns",          client.get_godowns,
             supa.upsert_godowns),
            ("Cost Categories",  client.get_cost_categories,
             supa.upsert_cost_categories),
            ("Cost Centres",     client.get_cost_centres,
             supa.upsert_cost_centres),
            ("Voucher Types",    client.get_voucher_types,
             supa.upsert_voucher_types),
        ]

        for label, fetch, upsert in simple_steps:
            try:
                records = fetch()
                for r in records:
                    r.setdefault("company_name", company)
                count = upsert(records)
                logger.info("  %s: %d", label, count)
            except Exception as ex:
                logger.warning("  %s failed: %s", label, ex)

        # Stock items: also extract godown-wise closing stock
        try:
            stock_records = client.get_stock_items()
            godown_rows: List[Any] = []
            for r in stock_records:
                r.setdefault("company_name", company)
                for gs in r.pop("_godown_stock", []):
                    gs["company_name"] = company
                    godown_rows.append(gs)
            count = supa.upsert_stock_items(stock_records)
            logger.info("  Stock Items: %d", count)
            gcount = supa.upsert_godown_stock(godown_rows)
            logger.info("  Godown Stock rows: %d", gcount)
        except Exception as ex:
            logger.warning("  Stock Items failed: %s", ex)


# ------------------------------------------------------------------
# Vouchers — one month at a time to avoid timeouts
# ------------------------------------------------------------------

def _month_ranges(from_date: date, to_date: date):
    cur = from_date.replace(day=1)
    while cur <= to_date:
        if cur.month == 12:
            end = cur.replace(day=31)
        else:
            end = cur.replace(month=cur.month + 1, day=1) - timedelta(days=1)
        yield cur, min(end, to_date)
        if cur.month == 12:
            cur = cur.replace(year=cur.year + 1, month=1, day=1)
        else:
            cur = cur.replace(month=cur.month + 1, day=1)


def import_vouchers(from_date: date, to_date: date) -> None:
    companies = _get_companies()
    if not companies:
        return

    host: str = cfg["tally"]["host"]
    port: int = cfg["tally"]["port"]

    logger.info("Importing vouchers %s → %s …", from_date, to_date)
    grand_total = 0

    for company in companies:
        client = TallyClient(host, port, company)
        company_total = 0

        for start, end in _month_ranges(from_date, to_date):
            try:
                records = client.get_vouchers(
                    from_date=start.strftime("%Y%m%d"),
                    to_date=end.strftime("%Y%m%d"),
                )
            except Exception as ex:
                logger.warning(
                    "  [%s] %s–%s: HTTP error — %s",
                    company, start.strftime("%b %Y"), end.strftime("%b %Y"), ex,
                )
                continue

            for r in records:
                r.setdefault("company_name", company)

            if records:
                count = supa.upsert_vouchers(records)
                company_total += count
                logger.info(
                    "  [%s] %s–%s: %d vouchers",
                    company, start.strftime("%b %Y"), end.strftime("%b %Y"), count,
                )
            else:
                logger.info(
                    "  [%s] %s–%s: 0 vouchers",
                    company, start.strftime("%b %Y"), end.strftime("%b %Y"),
                )

        logger.info("  [%s] subtotal: %d vouchers", company, company_total)
        grand_total += company_total

    logger.info("Vouchers total: %d", grand_total)


# ------------------------------------------------------------------
# Main
# ------------------------------------------------------------------

def _parse_date(s: str) -> date:
    return date(int(s[:4]), int(s[4:6]), int(s[6:8]))


if __name__ == "__main__":
    args = sys.argv[1:]

    skip_masters  = "--only-vouchers" in args
    skip_vouchers = "--skip-vouchers" in args

    from_date = date(2000, 4, 1)
    to_date   = date.today()

    if "--from" in args:
        from_date = _parse_date(args[args.index("--from") + 1])
    if "--to" in args:
        to_date = _parse_date(args[args.index("--to") + 1])

    logger.info("=" * 60)
    logger.info("Tally Historical Import")
    logger.info("  Masters  : %s", "SKIP" if skip_masters  else "YES")
    logger.info(
        "  Vouchers : %s",
        "SKIP" if skip_vouchers else f"{from_date} → {to_date}",
    )
    logger.info("=" * 60)

    if not skip_masters:
        import_masters()

    if not skip_vouchers:
        import_vouchers(from_date, to_date)

    logger.info("Resolving FK references (name → guid) …")
    for company in _get_companies():
        supa.resolve_fk_refs(company)

    logger.info("=" * 60)
    logger.info("Import complete! Run start.bat for ongoing sync.")
