"""
TallyPrime HTTP Client.

Uses the TallyPrime v2 XML API (documented at help.tallysolutions.com):
  HEADER: VERSION=1, TALLYREQUEST=Export, TYPE=COLLECTION|DATA, ID=<name>
  BODY/DESC: STATICVARIABLES + FETCHLIST

Each master type is fetched from its own named collection so no _type
post-filtering is needed.  Vouchers use TYPE=DATA + ID=Day Book with
SVFROMDATE/SVTODATE static variables.

Response structure (new API):
  ENVELOPE > HEADER (STATUS=1) > BODY > DATA > [COLLECTION|TALLYMESSAGE|direct elems]

The old TallyERP9/TallyPrime-v1 path
  ENVELOPE > BODY > IMPORTDATA > REQUESTDATA > TALLYMESSAGE
is also tried as a fallback.

Sanitiser strips two kinds of XML 1.0 illegal content that Tally embeds in
narration/party name fields:
  1. &#xNN; numeric char-refs to control codepoints (e.g. &#x1F;)
  2. Raw literal control bytes (e.g. 0x1E record-separator byte)
"""

from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET
import requests
from decimal import Decimal, InvalidOperation
from typing import Any, cast, Dict, List, Optional

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# XML sanitiser
# ---------------------------------------------------------------------------

_CHARREF = re.compile(r'&#(?:x([0-9A-Fa-f]+)|([0-9]+));')
_RAW_ILLEGAL = re.compile(r'[\x00-\x08\x0B\x0C\x0E-\x1F\x7F]')


def _sanitize_xml(text: str) -> str:
    """Strip XML 1.0 illegal char-refs and raw control bytes from Tally responses."""
    def _keep(m: "re.Match[str]") -> str:
        raw: str = m.group(0)
        hex_g: str = m.group(1) or ""
        dec_g: str = m.group(2) or ""
        try:
            cp = int(hex_g, 16) if hex_g else int(dec_g)
        except ValueError:
            return ""
        if (cp in (0x9, 0xA, 0xD)
                or 0x20 <= cp <= 0xD7FF
                or 0xE000 <= cp <= 0xFFFD
                or 0x10000 <= cp <= 0x10FFFF):
            return raw
        return ""
    text = _CHARREF.sub(_keep, text)
    return _RAW_ILLEGAL.sub("", text)


# ---------------------------------------------------------------------------
# Value converters
# ---------------------------------------------------------------------------

def _to_float(value: Any, default: float = 0.0) -> float:
    """'5000 Dr' → 5000.0  |  '3000 Cr' → -3000.0"""
    if not value:
        return default
    s = str(value).strip()
    is_cr = "Cr" in s
    clean = s.replace(" Dr", "").replace(" Cr", "").replace(",", "").strip()
    try:
        result = float(Decimal(clean))
        return -result if is_cr else result
    except (InvalidOperation, ValueError):
        return default


def _to_qty(value: Any, default: float = 0.0) -> float:
    """Extract numeric quantity from Tally qty strings.

    Tally appends the unit to quantity fields: '100 Kg', '5 Nos', '1,000 Pcs'.
    Also handles Dr/Cr suffix for balance direction.
    """
    if not value:
        return default
    s = str(value).strip().replace(",", "")
    is_cr = " Cr" in s
    parts = s.split()
    if parts:
        try:
            result = float(parts[0])
            return -result if is_cr else result
        except ValueError:
            pass
    return default


def _to_bool(value: Any) -> bool:
    return str(value).strip().lower() in ("yes", "true", "1")


def _to_date(value: Any) -> Optional[str]:
    """YYYYMMDD → YYYY-MM-DD"""
    v = str(value or "").strip()
    if len(v) == 8 and v.isdigit():
        return f"{v[:4]}-{v[4:6]}-{v[6:]}"
    return None


# ---------------------------------------------------------------------------
# XML → dict helpers
# ---------------------------------------------------------------------------

def _elem_to_dict(elem: ET.Element) -> Dict[str, Any]:
    """
    Convert one Tally XML element to a flat/nested dict.
    Attributes → uppercase keys.  .LIST wrappers are unwrapped.
    Repeated sibling tags are accumulated into a list.
    """
    d: Dict[str, Any] = {}
    for k, v in elem.attrib.items():
        d[k.upper()] = v

    tag_count: Dict[str, int] = {}
    for child in elem:
        t = child.tag.upper()
        tag_count[t] = tag_count.get(t, 0) + 1

    accumulated: Dict[str, List[Any]] = {}
    for child in elem:
        t = child.tag.upper()
        if t.endswith(".LIST"):
            d[t[:-5]] = [_elem_to_dict(sc) for sc in child]
            continue
        has_children = len(child) > 0
        if tag_count[t] > 1 or has_children:
            if t not in accumulated:
                accumulated[t] = []
            accumulated[t].append(
                _elem_to_dict(child) if has_children else (child.text or "")
            )
        else:
            d[t] = child.text or ""

    d.update(accumulated)  # type: ignore[arg-type]
    return d


def _parse_tally_response(root: ET.Element) -> List[Dict[str, Any]]:
    """
    Extract rows from a TallyPrime export XML response.

    Tries multiple known response structures in priority order:
      1. BODY/DATA/TALLYMESSAGE  — new TallyPrime API (TYPE=COLLECTION)
      2. BODY/DATA/COLLECTION    — new TallyPrime API (COLLECTION wrapper)
      3. BODY/IMPORTDATA/REQUESTDATA/TALLYMESSAGE  — old TallyPrime/ERP9 API
      4. TALLYMESSAGE anywhere   — last-resort generic search
      5. COLLECTION anywhere
      6. Direct children of BODY/DATA (no wrapper at all)

    Each row gets _type = XML element tag (e.g. "LEDGER", "VOUCHER").
    """
    for xpath in (
        ".//BODY/DATA/TALLYMESSAGE",
        ".//BODY/DATA/COLLECTION",
        ".//BODY/IMPORTDATA/REQUESTDATA/TALLYMESSAGE",
        ".//TALLYMESSAGE",
        ".//COLLECTION",
    ):
        node = root.find(xpath)
        if node is not None and len(node) > 0:
            rows: List[Dict[str, Any]] = []
            for e in node:
                row = _elem_to_dict(e)
                row["_type"] = e.tag.upper()
                rows.append(row)
            return rows

    # Fallback: records directly under BODY/DATA (no wrapper element)
    data_node = root.find(".//BODY/DATA")
    if data_node is not None and len(data_node) > 0:
        rows = []
        for e in data_node:
            tag_up = e.tag.upper()
            if tag_up in ("TALLYMESSAGE", "COLLECTION"):
                continue
            row = _elem_to_dict(e)
            row["_type"] = tag_up
            rows.append(row)
        if rows:
            return rows

    return []


# ---------------------------------------------------------------------------
# Row accessors
# ---------------------------------------------------------------------------

def _get(row: Dict[str, Any], *keys: str, default: str = "") -> str:
    upper = {k.upper(): v for k, v in row.items()}
    for key in keys:
        v = upper.get(key.upper())
        if v is not None and v != "":
            return str(v).strip()
    return default


def _items(data: Any) -> List[Dict[str, Any]]:
    if isinstance(data, list):
        return [cast(Dict[str, Any], x) for x in cast(List[Any], data) if isinstance(x, dict)]
    return []


def _sub(row: Dict[str, Any], *keys: str) -> List[Dict[str, Any]]:
    for key in keys:
        for variant in (key.upper(), key, key.lower()):
            v: Any = row.get(variant)
            if isinstance(v, list):
                return [cast(Dict[str, Any], x) for x in cast(List[Any], v) if isinstance(x, dict)]
            if isinstance(v, dict):
                return [cast(Dict[str, Any], v)]
    return []


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------

class TallyClient:
    def __init__(self, host: str = "localhost", port: int = 9000, company: str = "") -> None:
        self.base_url = f"http://{host}:{port}"
        self.company = company
        self._session = requests.Session()
        self._session.headers.update({"Content-Type": "text/xml; charset=utf-8"})

    def _co(self) -> str:
        if self.company:
            return f"<SVCURRENTCOMPANY>{self.company}</SVCURRENTCOMPANY>"
        return ""

    def _req(
        self,
        req_id: str,
        req_type: str = "COLLECTION",
        fetch_fields: Optional[List[str]] = None,
        extra_vars: str = "",
    ) -> str:
        """
        Build a TallyPrime v2 export XML request.

        req_type:
          "COLLECTION" — named TDL collection (Ledger, Group, StockItem, ...)
          "DATA"       — named report (Day Book, Balance Sheet, ...)
        fetch_fields:
          List of TDL method/field names to include in the response.
          Without this, Tally returns a minimal default field set that
          often omits GUID and other fields needed for upsert.
        """
        fetch_xml = ""
        if fetch_fields:
            items = "".join(f"<FETCH>{f}</FETCH>" for f in fetch_fields)
            fetch_xml = f"<FETCHLIST>{items}</FETCHLIST>"
        return (
            "<ENVELOPE>"
            "<HEADER>"
            "<VERSION>1</VERSION>"
            "<TALLYREQUEST>Export</TALLYREQUEST>"
            f"<TYPE>{req_type}</TYPE>"
            f"<ID>{req_id}</ID>"
            "</HEADER>"
            "<BODY><DESC>"
            f"<STATICVARIABLES>{self._co()}{extra_vars}</STATICVARIABLES>"
            f"{fetch_xml}"
            "</DESC></BODY>"
            "</ENVELOPE>"
        )

    def _post(self, xml: str) -> List[Dict[str, Any]]:
        try:
            resp = self._session.post(
                self.base_url, data=xml.encode("utf-8"), timeout=120
            )
            resp.raise_for_status()
            raw = resp.text.strip()
            text = _sanitize_xml(raw)

            try:
                root = ET.fromstring(text)
            except ET.ParseError as e:
                logger.error(
                    "XML parse error from Tally: %s\nFirst 600 chars:\n%s",
                    e, text[:600],
                )
                raise ValueError(f"Invalid XML: {e}") from e

            # Check for Tally error responses
            line_err = root.find(".//LINEERROR")
            if line_err is not None and (line_err.text or "").strip():
                raise ValueError(f"Tally error: {(line_err.text or '').strip()}")

            if root.tag == "RESPONSE":
                body_text = (root.text or "").strip()
                if body_text:
                    raise ValueError(f"Tally error: {body_text}")

            rows = _parse_tally_response(root)
            if not rows:
                logger.warning(
                    "Tally returned 0 rows for request ID in XML below.\n"
                    "Root tag: <%s>  First 500 chars of response:\n%s",
                    root.tag, text[:500],
                )
            return rows

        except requests.RequestException as exc:
            logger.error("Tally HTTP error: %s", exc)
            raise

    def ping(self) -> bool:
        try:
            self._post(self._req("Ledger", "COLLECTION", ["Name"]))
            return True
        except Exception:
            return False

    # -----------------------------------------------------------------------
    # Masters — one targeted collection request per entity type.
    # No shared "All Masters" call; no _type filtering needed.
    # The FETCHLIST ensures TallyPrime returns every field we need,
    # including GUID (critical for Supabase upsert deduplication).
    # -----------------------------------------------------------------------

    def get_groups(self, alter_id_from: int = 0) -> List[Dict[str, Any]]:
        data = self._post(self._req("Group", "COLLECTION", [
            "Name", "Parent", "GUID", "AlterID",
            "IsPrimary", "IsRevenue", "AffectsGrossProfit", "AlterDate",
        ]))
        out: List[Dict[str, Any]] = []
        for row in _items(data):
            name = _get(row, "NAME")
            if not name:
                continue
            alter_id = int(_get(row, "ALTERID") or 0)
            if alter_id_from and alter_id <= alter_id_from:
                continue
            out.append({
                "guid":                 _get(row, "GUID") or name,
                "alter_id":             alter_id,
                "name":                 name,
                "parent":               _get(row, "PARENT"),
                "is_primary":           _to_bool(_get(row, "ISPRIMARY")),
                "is_revenue":           _to_bool(_get(row, "ISREVENUE")),
                "affects_gross_profit": _to_bool(_get(row, "AFFECTSGROSSPROFIT")),
                "alter_date":           _to_date(_get(row, "ALTERDATE")),
                "is_deleted":           False,
            })
        return out

    def get_ledgers(self, alter_id_from: int = 0) -> List[Dict[str, Any]]:
        data = self._post(self._req("Ledger", "COLLECTION", [
            "Name", "Parent", "GUID", "AlterID",
            "OpeningBalance", "ClosingBalance",
            "IsBillWiseOn", "CostCentresOn", "IsRevenue",
            "GSTRegistrationType", "PartyGSTIN",
            "Email", "MobileNo", "PhoneNo",
            "StateName", "CountryName", "PINCode",
            "CurrencyName", "BankAcNo", "IFSCode", "AlterDate",
        ]))
        out: List[Dict[str, Any]] = []
        for row in _items(data):
            name = _get(row, "NAME")
            if not name:
                continue
            alter_id = int(_get(row, "ALTERID") or 0)
            if alter_id_from and alter_id <= alter_id_from:
                continue
            out.append({
                "guid":                  _get(row, "GUID") or name,
                "alter_id":              alter_id,
                "name":                  name,
                "parent":                _get(row, "PARENT"),
                "opening_balance":       _to_float(_get(row, "OPENINGBALANCE")),
                "closing_balance":       _to_float(_get(row, "CLOSINGBALANCE")),
                "is_bill_wise_on":       _to_bool(_get(row, "ISBILLWISEON")),
                "cost_centres_on":       _to_bool(_get(row, "COSTCENTRESON")),
                "is_revenue":            _to_bool(_get(row, "ISREVENUE")),
                "gst_registration_type": _get(row, "GSTREGISTRATIONTYPE"),
                "gstin":                 _get(row, "PARTYGSTIN"),
                "email":                 _get(row, "EMAIL"),
                "mobile_no":             _get(row, "MOBILENO"),
                "phone":                 _get(row, "PHONENO"),
                "state":                 _get(row, "STATENAME"),
                "country":               _get(row, "COUNTRYNAME"),
                "pin_code":              _get(row, "PINCODE"),
                "currency_name":         _get(row, "CURRENCYNAME"),
                "bank_account_no":       _get(row, "BANKACNO"),
                "ifsc_code":             _get(row, "IFSCODE"),
                "alter_date":            _to_date(_get(row, "ALTERDATE")),
                "is_deleted":            False,
            })
        return out

    def get_stock_groups(self, alter_id_from: int = 0) -> List[Dict[str, Any]]:
        data = self._post(self._req("StockGroup", "COLLECTION", [
            "Name", "Parent", "GUID", "AlterID", "IsAddable", "AlterDate",
        ]))
        out: List[Dict[str, Any]] = []
        for row in _items(data):
            name = _get(row, "NAME")
            if not name:
                continue
            alter_id = int(_get(row, "ALTERID") or 0)
            if alter_id_from and alter_id <= alter_id_from:
                continue
            out.append({
                "guid":       _get(row, "GUID") or name,
                "alter_id":   alter_id,
                "name":       name,
                "parent":     _get(row, "PARENT"),
                "is_addable": _get(row, "ISADDABLE").lower() != "no",
                "alter_date": _to_date(_get(row, "ALTERDATE")),
                "is_deleted": False,
            })
        return out

    def get_stock_categories(self, alter_id_from: int = 0) -> List[Dict[str, Any]]:
        data = self._post(self._req("StockCategory", "COLLECTION", [
            "Name", "Parent", "GUID", "AlterID", "AlterDate",
        ]))
        out: List[Dict[str, Any]] = []
        for row in _items(data):
            name = _get(row, "NAME")
            if not name:
                continue
            alter_id = int(_get(row, "ALTERID") or 0)
            if alter_id_from and alter_id <= alter_id_from:
                continue
            out.append({
                "guid":       _get(row, "GUID") or name,
                "alter_id":   alter_id,
                "name":       name,
                "parent":     _get(row, "PARENT"),
                "alter_date": _to_date(_get(row, "ALTERDATE")),
                "is_deleted": False,
            })
        return out

    def get_units(self, alter_id_from: int = 0) -> List[Dict[str, Any]]:
        data = self._post(self._req("Unit", "COLLECTION", [
            "Name", "FormalName", "GUID", "AlterID",
            "IsSimplex", "BaseUnits", "AdditionalUnits",
            "Conversion", "Decimals", "AlterDate",
        ]))
        out: List[Dict[str, Any]] = []
        for row in _items(data):
            name = _get(row, "NAME")
            if not name:
                continue
            alter_id = int(_get(row, "ALTERID") or 0)
            if alter_id_from and alter_id <= alter_id_from:
                continue
            out.append({
                "guid":             _get(row, "GUID") or name,
                "alter_id":         alter_id,
                "name":             name,
                "formal_name":      _get(row, "FORMALNAME"),
                "is_simplex":       _get(row, "ISSIMPLEX").lower() != "no",
                "base_units":       _get(row, "BASEUNITS"),
                "additional_units": _get(row, "ADDITIONALUNITS"),
                "conversion":       int(_get(row, "CONVERSION") or 1),
                "decimals":         int(_get(row, "DECIMALS") or 0),
                "alter_date":       _to_date(_get(row, "ALTERDATE")),
                "is_deleted":       False,
            })
        return out

    def get_godowns(self, alter_id_from: int = 0) -> List[Dict[str, Any]]:
        data = self._post(self._req("Godown", "COLLECTION", [
            "Name", "Parent", "GUID", "AlterID", "Address", "AlterDate",
        ]))
        out: List[Dict[str, Any]] = []
        for row in _items(data):
            name = _get(row, "NAME")
            if not name:
                continue
            alter_id = int(_get(row, "ALTERID") or 0)
            if alter_id_from and alter_id <= alter_id_from:
                continue
            out.append({
                "guid":       _get(row, "GUID") or name,
                "alter_id":   alter_id,
                "name":       name,
                "parent":     _get(row, "PARENT"),
                "address":    _get(row, "ADDRESS"),
                "alter_date": _to_date(_get(row, "ALTERDATE")),
                "is_deleted": False,
            })
        return out

    def get_cost_categories(self, alter_id_from: int = 0) -> List[Dict[str, Any]]:
        data = self._post(self._req("CostCategory", "COLLECTION", [
            "Name", "GUID", "AlterID",
            "AllocateRevenue", "AllocateNonRevenue", "AlterDate",
        ]))
        out: List[Dict[str, Any]] = []
        for row in _items(data):
            name = _get(row, "NAME")
            if not name:
                continue
            alter_id = int(_get(row, "ALTERID") or 0)
            if alter_id_from and alter_id <= alter_id_from:
                continue
            out.append({
                "guid":                 _get(row, "GUID") or name,
                "alter_id":             alter_id,
                "name":                 name,
                "allocate_revenue":     _to_bool(_get(row, "ALLOCATEREVENUE")),
                "allocate_non_revenue": _to_bool(_get(row, "ALLOCATENONREVENUE")),
                "alter_date":           _to_date(_get(row, "ALTERDATE")),
                "is_deleted":           False,
            })
        return out

    def get_cost_centres(self, alter_id_from: int = 0) -> List[Dict[str, Any]]:
        data = self._post(self._req("CostCentre", "COLLECTION", [
            "Name", "Parent", "Category", "GUID", "AlterID",
            "Email", "AlterDate",
        ]))
        out: List[Dict[str, Any]] = []
        for row in _items(data):
            name = _get(row, "NAME")
            if not name:
                continue
            alter_id = int(_get(row, "ALTERID") or 0)
            if alter_id_from and alter_id <= alter_id_from:
                continue
            out.append({
                "guid":       _get(row, "GUID") or name,
                "alter_id":   alter_id,
                "name":       name,
                "parent":     _get(row, "PARENT"),
                "category":   _get(row, "CATEGORY"),
                "email":      _get(row, "EMAIL"),
                "alter_date": _to_date(_get(row, "ALTERDATE")),
                "is_deleted": False,
            })
        return out

    def get_stock_items(
        self, alter_id_from: int = 0
    ) -> List[Dict[str, Any]]:
        data = self._post(self._req("StockItem", "COLLECTION", [
            "Name", "Parent", "Category", "GUID", "AlterID",
            "BaseUnits", "AdditionalUnits",
            "OpeningBalance", "OpeningRate", "OpeningValue",
            "ClosingBalance", "ClosingRate", "ClosingValue",
            "GSTApplicable", "Taxability", "HSNCode", "HSNDescription",
            "AlterDate",
            # BatchAllocations gives godown-wise current stock breakdown
            "BatchAllocations",
        ]))
        out: List[Dict[str, Any]] = []
        for row in _items(data):
            name = _get(row, "NAME")
            if not name:
                continue
            alter_id = int(_get(row, "ALTERID") or 0)
            if alter_id_from and alter_id <= alter_id_from:
                continue
            guid = _get(row, "GUID") or name

            # Godown-wise stock from BatchAllocations sub-collection.
            # Each allocation has GodownName, ClosingBalance, ClosingValue.
            godown_stock: List[Dict[str, Any]] = []
            for ba in _sub(row, "BATCHALLOCATIONS"):
                gname = _get(ba, "GODOWNNAME")
                qty = _to_qty(_get(ba, "CLOSINGBALANCE"))
                val = _to_float(_get(ba, "CLOSINGVALUE"))
                if gname:
                    godown_stock.append({
                        "stock_item_guid": guid,
                        "stock_item_name": name,
                        "godown_name":     gname,
                        "quantity":        qty,
                        "value":           val,
                        "rate": (
                            val / qty if qty else 0.0
                        ),
                    })

            out.append({
                "guid":             guid,
                "alter_id":         alter_id,
                "name":             name,
                "parent":           _get(row, "PARENT"),
                "category":         _get(row, "CATEGORY"),
                "base_units":       _get(row, "BASEUNITS"),
                "additional_units": _get(row, "ADDITIONALUNITS"),
                "opening_quantity": _to_qty(
                    _get(row, "OPENINGBALANCE")
                ),
                "opening_rate":     _to_float(
                    _get(row, "OPENINGRATE")
                ),
                "opening_value":    _to_float(
                    _get(row, "OPENINGVALUE")
                ),
                "closing_quantity": _to_qty(
                    _get(row, "CLOSINGBALANCE")
                ),
                "closing_rate":     _to_float(
                    _get(row, "CLOSINGRATE")
                ),
                "closing_value":    _to_float(
                    _get(row, "CLOSINGVALUE")
                ),
                "gst_applicable":   _get(row, "GSTAPPLICABLE"),
                "taxability":       _get(row, "TAXABILITY"),
                "hsn_code":         _get(row, "HSNCODE"),
                "hsn_description":  _get(row, "HSNDESCRIPTION"),
                "alter_date":       _to_date(_get(row, "ALTERDATE")),
                "is_deleted":       False,
                "_godown_stock":    godown_stock,
            })
        return out

    def get_voucher_types(self, alter_id_from: int = 0) -> List[Dict[str, Any]]:
        data = self._post(self._req("VoucherType", "COLLECTION", [
            "Name", "Parent", "GUID", "AlterID",
            "NumberingMethod", "IsActive", "AlterDate",
        ]))
        out: List[Dict[str, Any]] = []
        for row in _items(data):
            name = _get(row, "NAME")
            if not name:
                continue
            alter_id = int(_get(row, "ALTERID") or 0)
            if alter_id_from and alter_id <= alter_id_from:
                continue
            out.append({
                "guid":             _get(row, "GUID") or name,
                "alter_id":         alter_id,
                "name":             name,
                "parent":           _get(row, "PARENT"),
                "numbering_method": _get(row, "NUMBERINGMETHOD"),
                "is_active":        _get(row, "ISACTIVE").lower() != "no",
                "alter_date":       _to_date(_get(row, "ALTERDATE")),
                "is_deleted":       False,
            })
        return out

    # -----------------------------------------------------------------------
    # Vouchers  — Day Book report with date range.
    # TYPE=DATA because Day Book is a named report, not a raw collection.
    # -----------------------------------------------------------------------

    def get_vouchers(
        self,
        from_date: str = "",
        to_date: str = "",
        alter_id_from: int = 0,
    ) -> List[Dict[str, Any]]:
        extra = ""
        if from_date:
            extra += f"<SVFROMDATE>{from_date}</SVFROMDATE>"
        if to_date:
            extra += f"<SVTODATE>{to_date}</SVTODATE>"

        data = self._post(self._req(
            "Day Book",
            req_type="DATA",
            fetch_fields=[
                "GUID", "AlterID", "Date", "VoucherNumber", "VoucherTypeName",
                "PartyLedgerName", "Amount", "Narration", "Reference",
                "IsOptional", "IsCancelled", "AlterDate",
                "AllLedgerEntries", "InventoryEntries",
            ],
            extra_vars=extra,
        ))

        out: List[Dict[str, Any]] = []
        for row in _items(data):
            if row.get("_type") != "VOUCHER":
                continue
            guid = _get(row, "GUID")
            if not guid:
                continue
            alter_id = int(_get(row, "ALTERID") or 0)
            if alter_id_from and alter_id <= alter_id_from:
                continue

            ledger_entries: List[Dict[str, Any]] = []
            for le in _sub(row, "ALLLEDGERENTRIES"):
                ln = _get(le, "LEDGERNAME")
                if ln:
                    ledger_entries.append({
                        "ledger_name":        ln,
                        "amount":             _to_float(_get(le, "AMOUNT")),
                        "is_deemed_positive": _to_bool(_get(le, "ISDEEMEDPOSITIVE")),
                    })

            inv_entries: List[Dict[str, Any]] = []
            for ie in _sub(row, "INVENTORYENTRIES", "ALLINVENTORYENTRIES"):
                sn = _get(ie, "STOCKITEMNAME")
                if sn:
                    inv_entries.append({
                        "stock_item_name": sn,
                        "quantity":        _to_float(_get(ie, "ACTUALQTY")),
                        "billed_qty":      _to_float(_get(ie, "BILLEDQTY")),
                        "rate":            _to_float(_get(ie, "RATE")),
                        "amount":          _to_float(_get(ie, "AMOUNT")),
                        "godown_name":     _get(ie, "GODOWNNAME"),
                        "batch_name":      _get(ie, "BATCHNAME"),
                    })

            date_val = _get(row, "DATE")
            out.append({
                "guid":           guid,
                "alter_id":       alter_id,
                "date":           _to_date(date_val) or date_val,
                "voucher_number": _get(row, "VOUCHERNUMBER"),
                "voucher_type":   _get(row, "VOUCHERTYPENAME", "VCHTYPE"),
                "party_name":     _get(row, "PARTYLEDGERNAME"),
                "amount":         _to_float(_get(row, "AMOUNT")),
                "narration":      _get(row, "NARRATION"),
                "reference":      _get(row, "REFERENCE"),
                "is_optional":    _to_bool(_get(row, "ISOPTIONAL")),
                "is_cancelled":   _to_bool(_get(row, "ISCANCELLED")),
                "alter_date":     _to_date(_get(row, "ALTERDATE")),
                "is_deleted":     False,
                "_ledger_entries":    ledger_entries,
                "_inventory_entries": inv_entries,
            })

        return out
