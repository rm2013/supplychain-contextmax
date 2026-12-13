from __future__ import annotations

import hashlib
from typing import Any, Dict, List, Optional

ACTION_TYPES = ("create_purchase_order", "expedite_shipment", "transfer_stock")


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
        "item_id",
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
    child_keys = ("bom_components", "bom", "components", "children", "bom_children")

    def _child_ids(child: Any) -> List[str]:
        if isinstance(child, dict):
            ids = [child.get(key) for key in ("child_sku", "sku", "id")]
            for alt in child.get("alternate_skus") or []:
                ids.append(alt)
            return [str(i) for i in ids if isinstance(i, str) and i.strip()]
        return [str(child)] if child is not None else []

    for rec_type, rec in _iter_records(dataset):
        if rec_type == "item":
            item_sku = rec.get("sku") or rec.get("id")
            if item_sku == clean_sku:
                matched_items.append(rec)
            for child_key in child_keys:
                children = rec.get(child_key)
                if not isinstance(children, list):
                    continue
                if item_sku == clean_sku:
                    bom_children.extend(children)
                if any(clean_sku in _child_ids(child) for child in children):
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
            if rec.get("on_hand_qty") is not None:
                qty = float(rec.get("on_hand_qty") or 0) - float(rec.get("reserved_qty") or 0)
            else:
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
            qty = rec.get("quantity")
            if qty is None:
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


def propose_action(
    dataset: Any,
    action_type: str,
    sku: str,
    quantity: float,
    rationale: Optional[str] = None,
) -> Dict[str, Any]:
    """Drafts a write action with a dry-run diff; it is never executed by the agent.

    Approval is an explicit human decision handled by the HITL console, which is
    why this tool only returns a pending proposal.
    """
    clean_type = (action_type or "").strip()
    clean_sku = (sku or "").strip()
    if clean_type not in ACTION_TYPES:
        return {"error": f"Unsupported action_type '{action_type}'.", "supported": list(ACTION_TYPES)}
    if not clean_sku:
        return {"error": "sku is required to draft an action."}
    try:
        qty = float(quantity)
    except (TypeError, ValueError):
        return {"error": f"quantity must be numeric, got {quantity!r}."}
    if qty <= 0:
        return {"error": "quantity must be greater than zero."}

    balances = [
        rec
        for rec_type, rec in _iter_records(dataset)
        if rec_type == "balance" and str(rec.get("sku") or rec.get("item_id") or "") == clean_sku
    ]
    orders = [
        rec
        for rec_type, rec in _iter_records(dataset)
        if rec_type == "order" and str(rec.get("sku") or rec.get("item_id") or "") == clean_sku
    ]

    available = 0.0
    inbound = 0.0
    locations: Dict[str, float] = {}
    for bal in balances:
        try:
            on_hand = float(bal.get("on_hand_qty") or 0)
            reserved = float(bal.get("reserved_qty") or 0)
            available += on_hand - reserved
            inbound += float(bal.get("inbound_qty") or 0)
            loc = str(bal.get("location_id") or "UNKNOWN")
            locations[loc] = locations.get(loc, 0.0) + (on_hand - reserved)
        except (TypeError, ValueError):
            continue

    open_states = {"open", "scheduled", "in_progress", "pending", "at_risk", "delayed"}
    open_order_qty = 0.0
    for order in orders:
        if str(order.get("status") or "").lower() in open_states:
            try:
                open_order_qty += float(order.get("quantity") or 0)
            except (TypeError, ValueError):
                continue

    before = {
        "available_qty": round(available, 2),
        "inbound_qty": round(inbound, 2),
        "open_order_qty": round(open_order_qty, 2),
        "locations": {loc: round(value, 2) for loc, value in sorted(locations.items())},
    }

    if clean_type == "create_purchase_order":
        after = {
            **before,
            "inbound_qty": round(before["inbound_qty"] + qty, 2),
            "open_order_qty": round(before["open_order_qty"] + qty, 2),
        }
        diff = {"inbound_qty": f"+{qty:g}", "open_order_qty": f"+{qty:g}"}
        side_effects = [f"Create draft purchase order for {qty:g} x {clean_sku}.", "Supplier confirmation still required."]
    elif clean_type == "expedite_shipment":
        after = {**before, "eta_improvement_days": 7}
        diff = {"eta_improvement_days": "+7 (earlier)"}
        side_effects = [f"Request expedited shipping for {qty:g} x {clean_sku}.", "May incur freight premium."]
    else:  # transfer_stock
        source = max(before["locations"], key=before["locations"].get) if before["locations"] else None
        target = min(before["locations"], key=before["locations"].get) if len(before["locations"]) > 1 else None
        moved = min(qty, before["locations"].get(source, 0.0)) if source else 0.0
        after = {**before, "locations": dict(before["locations"])}
        if source and target and moved > 0:
            after["locations"][source] = round(after["locations"][source] - moved, 2)
            after["locations"][target] = round(after["locations"][target] + moved, 2)
        diff = {"transfer": f"{moved:g} x {clean_sku} from {source or 'n/a'} to {target or 'n/a'}"}
        side_effects = ["Creates an internal transfer order.", "Total on-hand is unchanged; only location allocation moves."]

    digest = hashlib.sha256(f"{clean_type}|{clean_sku}|{qty:g}".encode()).hexdigest()[:8].upper()
    return {
        "proposal": {
            "proposal_id": f"ACT-{digest}",
            "action_type": clean_type,
            "sku": clean_sku,
            "quantity": qty,
            "rationale": (rationale or "").strip()
            or f"Operator review requested for {clean_type} on {clean_sku}.",
            "dry_run": {
                "before": before,
                "after": after,
                "diff": diff,
                "side_effects": side_effects,
                "reversible": True,
            },
            "status": "pending_approval",
            "executed": False,
        },
        "requires_operator_approval": True,
        "note": "Dry run only: no write was performed. The HITL console must approve before execution.",
    }
