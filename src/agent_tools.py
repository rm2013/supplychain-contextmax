from __future__ import annotations

from typing import Any, Dict, List, Optional


def _to_dict(obj: Any) -> Dict[str, Any]:
    if isinstance(obj, dict):
        return obj
    if hasattr(obj, "model_dump"):
        return obj.model_dump()
    if hasattr(obj, "__dict__"):
        return dict(vars(obj))
    return {"value": obj}


def _iter_records(dataset: Any) -> List[tuple[str, Dict[str, Any]]]:
    sections = [
        ("item", getattr(dataset, "items", None)),
        ("balance", getattr(dataset, "balances", None)),
        ("order", getattr(dataset, "orders", None)),
        ("log", getattr(dataset, "logs", None)),
        ("supplier", getattr(dataset, "suppliers", None)),
        ("shipment", getattr(dataset, "shipments", None)),
    ]
    out: List[tuple[str, Dict[str, Any]]] = []
    for rec_type, items in sections:
        if isinstance(items, list):
            for entry in items:
                out.append((rec_type, _to_dict(entry)))
    return out


def _matches_id(rec: Dict[str, Any], target_id: str) -> bool:
    id_fields = (
        "id",
        "sku",
        "part_id",
        "balance_id",
        "order_id",
        "customer_order_id",
        "work_order_id",
        "log_id",
        "supplier_id",
        "shipment_id",
        "lot_id",
    )
    for key in id_fields:
        val = rec.get(key)
        if isinstance(val, str) and val.strip() == target_id:
            return True
    return False


def get_record_by_id(dataset: Any, record_id: str) -> Dict[str, Any]:
    """Read-only lookup of a single record across dataset collections by ID or SKU."""
    clean_id = (record_id or "").strip()
    matches: List[Dict[str, Any]] = []
    for rec_type, rec in _iter_records(dataset):
        if _matches_id(rec, clean_id):
            matches.append({"record_type": rec_type, "record": rec})

    if not matches:
        return {
            "found": False,
            "record_id": clean_id,
            "matches": [],
        }
    if len(matches) == 1:
        return {
            "found": True,
            "record_id": clean_id,
            "record_type": matches[0]["record_type"],
            "record": matches[0]["record"],
        }
    return {
        "found": True,
        "record_id": clean_id,
        "match_count": len(matches),
        "matches": matches[:20],
    }


def trace_bom_and_stock(dataset: Any, sku: str) -> Dict[str, Any]:
    """Read-only trace of BOM relationships, warehouse balances, and orders for a SKU."""
    clean_sku = (sku or "").strip()
    matched_items: List[Dict[str, Any]] = []
    bom_children: List[Any] = []
    parent_assemblies: List[str] = []

    for rec_type, rec in _iter_records(dataset):
        if rec_type == "item":
            item_sku = rec.get("sku") or rec.get("id")
            if item_sku == clean_sku:
                matched_items.append(rec)
                for child_key in ("bom", "components", "children", "bom_children"):
                    if isinstance(rec.get(child_key), list):
                        bom_children.extend(rec[child_key])
            for child_key in ("bom", "components", "children", "bom_children"):
                children = rec.get(child_key)
                if isinstance(children, list):
                    for child in children:
                        child_id = child.get("sku") or child.get("id") if isinstance(child, dict) else child
                        if child_id == clean_sku:
                            parent_id = rec.get("sku") or rec.get("id")
                            if parent_id and parent_id not in parent_assemblies:
                                parent_assemblies.append(str(parent_id))

    balances = [
        rec
        for rec_type, rec in _iter_records(dataset)
        if rec_type == "balance" and (rec.get("sku") == clean_sku or rec.get("item_id") == clean_sku)
    ]
    orders = [
        rec
        for rec_type, rec in _iter_records(dataset)
        if rec_type == "order"
        and (
            rec.get("sku") == clean_sku
            or rec.get("item_id") == clean_sku
            or clean_sku in str(rec)
        )
    ]

    return {
        "sku": clean_sku,
        "items": matched_items[:10],
        "bom_children": bom_children[:50],
        "parent_assemblies": parent_assemblies[:25],
        "balances": balances[:25],
        "orders": orders[:25],
    }


def search_logs(
    dataset: Any,
    query: str,
    sku: Optional[str] = None,
    supplier_id: Optional[str] = None,
    after_date: Optional[str] = None,
) -> Dict[str, Any]:
    """Read-only search across operational logs, notes, email threads, and OCR fields."""
    q = (query or "").strip().lower()
    logs = [rec for rec_type, rec in _iter_records(dataset) if rec_type == "log"]

    filtered: List[Dict[str, Any]] = []
    for log in logs:
        if sku and str(log.get("sku") or log.get("item_id") or "") != sku.strip():
            continue
        if supplier_id and str(log.get("supplier_id") or "") != supplier_id.strip():
            continue
        ts = str(log.get("recorded_at") or log.get("timestamp") or log.get("date") or "")
        if after_date and ts and ts < after_date.strip():
            continue

        haystack = " ".join(str(v) for v in log.values() if v is not None).lower()
        if not q or q in haystack:
            filtered.append(log)

    filtered.sort(
        key=lambda r: str(r.get("recorded_at") or r.get("timestamp") or r.get("date") or "")
    )
    return {
        "query": query,
        "total_matches": len(filtered),
        "returned": min(len(filtered), 25),
        "matches": filtered[:25],
    }


def run_deterministic_check(dataset: Any, sku: Optional[str] = None) -> Dict[str, Any]:
    """Read-only deterministic check for stock deficits, unverified OCR/cert flags, and log anomalies."""
    flags: List[Dict[str, Any]] = []
    target_sku = (sku or "").strip() or None

    balances_by_sku: Dict[str, float] = {}
    for rec_type, rec in _iter_records(dataset):
        if rec_type == "balance":
            b_sku = str(rec.get("sku") or rec.get("item_id") or "").strip()
            if not b_sku:
                continue
            if target_sku and b_sku != target_sku:
                continue
            qty = rec.get("qty") if rec.get("qty") is not None else rec.get("available_qty", 0)
            try:
                balances_by_sku[b_sku] = balances_by_sku.get(b_sku, 0.0) + float(qty or 0)
            except (TypeError, ValueError):
                pass

    orders_by_sku: Dict[str, float] = {}
    for rec_type, rec in _iter_records(dataset):
        if rec_type == "order":
            o_sku = str(rec.get("sku") or rec.get("item_id") or "").strip()
            if not o_sku:
                continue
            if target_sku and o_sku != target_sku:
                continue
            qty = rec.get("qty") if rec.get("qty") is not None else rec.get("order_qty", 0)
            try:
                orders_by_sku[o_sku] = orders_by_sku.get(o_sku, 0.0) + float(qty or 0)
            except (TypeError, ValueError):
                pass

    for check_sku in sorted(set(balances_by_sku) | set(orders_by_sku)):
        avail = balances_by_sku.get(check_sku, 0.0)
        req = orders_by_sku.get(check_sku, 0.0)
        if req > avail:
            flags.append(
                {
                    "code": "STOCK_DEFICIT",
                    "sku": check_sku,
                    "available_qty": avail,
                    "ordered_qty": req,
                }
            )

    for rec_type, rec in _iter_records(dataset):
        if rec_type == "log":
            log_sku = str(rec.get("sku") or rec.get("item_id") or "").strip()
            if target_sku and log_sku and log_sku != target_sku:
                continue
            text = " ".join(str(v) for v in rec.values() if v is not None).lower()
            if any(term in text for term in ("missing", "unverified", "unsigned", "delay", "hold", "shortage")):
                flags.append(
                    {
                        "code": "LOG_RISK_SIGNAL",
                        "log_id": rec.get("log_id") or rec.get("id"),
                        "sku": log_sku or None,
                        "recorded_at": rec.get("recorded_at") or rec.get("timestamp"),
                    }
                )

    return {
        "sku": target_sku,
        "flag_count": len(flags),
        "flags": flags[:50],
    }
