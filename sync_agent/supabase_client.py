"""
Supabase sync operations.
Uses the service_role key so RLS is bypassed — keep this key private.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List

from supabase import create_client, Client

logger = logging.getLogger(__name__)

BATCH = 500


def _chunks(lst: list, n: int):
    for i in range(0, len(lst), n):
        yield lst[i:i + n]


def _clean(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [{k: v for k, v in r.items() if not k.startswith("_")}
            for r in records]


class SupabaseSync:
    def __init__(
        self, url: str, service_role_key: str, batch_size: int = BATCH
    ) -> None:
        self._db: Client = create_client(url, service_role_key)
        self._batch = batch_size

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _upsert(
        self,
        table: str,
        records: List[Dict[str, Any]],
        conflict: str = "guid",
    ) -> int:
        if not records:
            return 0
        seen: Dict[str, Any] = {}
        for r in records:
            key = r.get(conflict, "")
            if key:
                seen[key] = r
        deduped = list(seen.values())
        total = 0
        for chunk in _chunks(deduped, self._batch):
            self._db.table(table).upsert(
                chunk, on_conflict=conflict
            ).execute()
            total += len(chunk)
        return total

    def _soft_delete(self, table: str, guid: str) -> None:
        self._db.table(table).update({
            "is_deleted": True,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }).eq("guid", guid).execute()

    # ------------------------------------------------------------------
    # Sync state
    # ------------------------------------------------------------------

    def get_last_alter_id(
        self, entity_type: str, company_name: str = ""
    ) -> int:
        try:
            res = (
                self._db.table("tally_sync_state")
                .select("last_alter_id")
                .eq("entity_type", entity_type)
                .eq("company_name", company_name)
                .single()
                .execute()
            )
            return int(res.data.get("last_alter_id", 0) or 0)
        except Exception:
            return 0

    def set_last_alter_id(
        self,
        entity_type: str,
        alter_id: int,
        count: int = 0,
        company_name: str = "",
    ) -> None:
        self._db.table("tally_sync_state").upsert(
            {
                "entity_type": entity_type,
                "company_name": company_name,
                "last_alter_id": alter_id,
                "last_synced_at": datetime.now(timezone.utc).isoformat(),
                "total_records": count,
            },
            on_conflict="entity_type,company_name",
        ).execute()

    def log_sync_start(
        self,
        sync_type: str,
        company_name: str = "",
        entity_type: str = "",
    ) -> int:
        res = (
            self._db.table("tally_sync_log")
            .insert({
                "sync_type": sync_type,
                "company_name": company_name,
                "entity_type": entity_type,
                "status": "running",
            })
            .execute()
        )
        return res.data[0]["id"] if res.data else 0

    def log_sync_done(
        self,
        log_id: int,
        upserted: int = 0,
        deleted: int = 0,
        error: str = "",
    ) -> None:
        if not log_id:
            return
        self._db.table("tally_sync_log").update({
            "records_upserted": upserted,
            "records_deleted": deleted,
            "status": "error" if error else "done",
            "error_message": error or None,
            "completed_at": datetime.now(timezone.utc).isoformat(),
        }).eq("id", log_id).execute()

    # ------------------------------------------------------------------
    # Masters
    # ------------------------------------------------------------------

    def upsert_companies(self, records: List[Dict[str, Any]]) -> int:
        return self._upsert("tally_companies", _clean(records))

    def upsert_groups(self, records: List[Dict[str, Any]]) -> int:
        return self._upsert("tally_groups", _clean(records))

    def upsert_ledgers(self, records: List[Dict[str, Any]]) -> int:
        return self._upsert("tally_ledgers", _clean(records))

    def upsert_stock_groups(self, records: List[Dict[str, Any]]) -> int:
        return self._upsert("tally_stock_groups", _clean(records))

    def upsert_stock_categories(self, records: List[Dict[str, Any]]) -> int:
        return self._upsert("tally_stock_categories", _clean(records))

    def upsert_units(self, records: List[Dict[str, Any]]) -> int:
        return self._upsert("tally_units", _clean(records))

    def upsert_godowns(self, records: List[Dict[str, Any]]) -> int:
        return self._upsert("tally_godowns", _clean(records))

    def upsert_cost_categories(self, records: List[Dict[str, Any]]) -> int:
        return self._upsert("tally_cost_categories", _clean(records))

    def upsert_cost_centres(self, records: List[Dict[str, Any]]) -> int:
        return self._upsert("tally_cost_centres", _clean(records))

    def upsert_stock_items(self, records: List[Dict[str, Any]]) -> int:
        return self._upsert("tally_stock_items", _clean(records))

    def upsert_voucher_types(self, records: List[Dict[str, Any]]) -> int:
        return self._upsert("tally_voucher_types", _clean(records))

    def upsert_godown_stock(
        self, records: List[Dict[str, Any]]
    ) -> int:
        return self._upsert(
            "tally_godown_stock",
            _clean(records),
            conflict="company_name,stock_item_guid,godown_name",
        )

    # ------------------------------------------------------------------
    # Vouchers (header + child entries in one call)
    # ------------------------------------------------------------------

    def upsert_vouchers(self, records: List[Dict[str, Any]]) -> int:
        if not records:
            return 0

        headers: List[Dict[str, Any]] = []
        all_ledger_entries: List[Dict[str, Any]] = []
        all_inv_entries: List[Dict[str, Any]] = []

        for r in records:
            guid = r["guid"]
            ledger_entries = r.pop("_ledger_entries", [])
            inv_entries = r.pop("_inventory_entries", [])
            headers.append(r)
            for le in ledger_entries:
                all_ledger_entries.append({"voucher_guid": guid, **le})
            for ie in inv_entries:
                all_inv_entries.append({"voucher_guid": guid, **ie})

        upserted = self._upsert("tally_vouchers", headers)

        guids = [h["guid"] for h in headers]
        for chunk in _chunks(guids, self._batch):
            self._db.table("tally_voucher_ledger_entries").delete().in_(
                "voucher_guid", chunk
            ).execute()
            self._db.table("tally_voucher_inventory_entries").delete().in_(
                "voucher_guid", chunk
            ).execute()

        if all_ledger_entries:
            for chunk in _chunks(all_ledger_entries, self._batch):
                self._db.table(
                    "tally_voucher_ledger_entries"
                ).insert(chunk).execute()

        if all_inv_entries:
            for chunk in _chunks(all_inv_entries, self._batch):
                self._db.table(
                    "tally_voucher_inventory_entries"
                ).insert(chunk).execute()

        return upserted

    # ------------------------------------------------------------------
    # FK resolution (name → guid) via Supabase SQL function
    # ------------------------------------------------------------------

    def resolve_fk_refs(self, company_name: str) -> None:
        """
        Populate *_guid FK columns by calling resolve_tally_fk_refs() in
        Supabase. Joins on name columns to resolve ledger → guid,
        stock_item → guid, voucher_type → guid, parent → guid, etc.

        Call after each import/sync run (masters must be written first).
        Requires migrate_add_fk_refs.sql to have been applied.
        """
        try:
            res = self._db.rpc(
                "resolve_tally_fk_refs",
                {"p_company_name": company_name},
            ).execute()
            if res.data:
                for row in res.data:
                    logger.info(
                        "  FK resolved %-50s %d rows",
                        row.get("resolved_entity", "?"),
                        row.get("rows_updated", 0),
                    )
        except Exception as exc:
            logger.warning(
                "resolve_fk_refs skipped (migration not applied?): %s",
                exc,
            )
        try:
            self._db.rpc(
                "resolve_godown_stock_fk",
                {"p_company_name": company_name},
            ).execute()
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Soft deletes
    # ------------------------------------------------------------------

    def delete_entity(self, entity_type: str, guid: str) -> None:
        table_map = {
            "ledger":         "tally_ledgers",
            "group":          "tally_groups",
            "stock_item":     "tally_stock_items",
            "stock_group":    "tally_stock_groups",
            "stock_category": "tally_stock_categories",
            "unit":           "tally_units",
            "godown":         "tally_godowns",
            "cost_category":  "tally_cost_categories",
            "cost_centre":    "tally_cost_centres",
            "voucher_type":   "tally_voucher_types",
            "voucher":        "tally_vouchers",
        }
        table = table_map.get(entity_type)
        if table:
            self._soft_delete(table, guid)
            logger.info("Soft-deleted %s %s", entity_type, guid)
        else:
            logger.warning(
                "Unknown entity_type for delete: %s", entity_type
            )
