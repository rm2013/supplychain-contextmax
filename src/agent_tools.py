from __future__ import annotations

from typing import Any
from src.schemas import OperationsDataset

TOOL_DEFINITIONS = [
    {
        "type": "function",
        "function": {
            "name": "get_record_by_id",
            "description": "Lookup full details of a specific ERP/QMS record by ID or SKU, including raw supplier emails and OCR scans.",
            "parameters": {
                "type": "object",
                "properties": {
                    "record_id": {
                        "type": "string",
                        "description": "Record ID or SKU string (e.g., ORD-CUST-9001, RAW-WIRE-99, BAL-001, LOG-WIRE-001)."
                    }
                },
                "required": ["record_id"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "trace_bom_and_stock",
            "description": "Explode multi-level parent/child BOM components for a SKU and aggregate warehouse balances and open orders.",
            "parameters": {
                "type": "object",
                "properties": {
                    "sku": {
                        "type": "string",
                        "description": "The SKU to trace (e.g., FG-PUMP-PRO, SUB-MOTOR-20, RAW-WIRE-99)."
                    }
                },
                "required": ["sku"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "search_logs",
            "description": "Filter supplier/quality/incident logs chronologically by keyword, SKU, or supplier ID to resolve timestamp conflicts.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Keyword search string (e.g., delay, EPDM, hardness, customs)."},
                    "sku": {"type": "string", "description": "Optional SKU filter."},
                    "supplier_id": {"type": "string", "description": "Optional supplier filter."},
                    "after_date": {"type": "string", "description": "Optional ISO date filter (YYYY-MM-DD)."}
                }
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "run_deterministic_check",
            "description": "Execute deterministic arithmetic pre-checks for exact negative stock and past-due/ETA dates across all orders and balances.",
            "parameters": {
                "type": "object",
                "properties": {
                    "sku": {"type": "string", "description": "Optional SKU filter to restrict deterministic check."}
                }
            }
        }
    }
]


class DatasetToolkit:
    def __init__(self, dataset: OperationsDataset) -> None:
        self.dataset = dataset
        self.valid_ids: set[str] = set()

        for item in dataset.items:
            self.valid_ids.add(item.item_id)
            self.valid_ids.add(item.sku)
        for bal in dataset.balances:
            self.valid_ids.add(bal.balance_id)
            self.valid_ids.add(bal.lot_id)
            self.valid_ids.add(bal.sku)
        for order in dataset.orders:
            self.valid_ids.add(order.order_id)
            self.valid_ids.add(order.sku)
        for log in dataset.logs:
            self.valid_ids.add(log.log_id)
            if log.sku:
                self.valid_ids.add(log.sku)

    def get_record_by_id(self, record_id: str) -> dict[str, Any]:
        rec_id = record_id.strip()
        for item in self.dataset.items:
            if item.item_id == rec_id or item.sku == rec_id:
                return {"found": True, "record_type": "item", "record": item.model_dump()}
        for bal in self.dataset.balances:
            if bal.balance_id == rec_id or bal.lot_id == rec_id:
                return {"found": True, "record_type": "balance", "record": bal.model_dump()}
        for order in self.dataset.orders:
            if order.order_id == rec_id:
                return {"found": True, "record_type": "order", "record": order.model_dump()}
        for log in self.dataset.logs:
            if log.log_id == rec_id:
                return {"found": True, "record_type": "log", "record": log.model_dump()}
        return {"found": False, "record_id": rec_id, "message": "Record ID not found in operational dataset."}

    def trace_bom_and_stock(self, sku: str) -> dict[str, Any]:
        target_sku = sku.strip()
        matching_items = [i.model_dump() for i in self.dataset.items if i.sku == target_sku]
        matching_balances = [b.model_dump() for b in self.dataset.balances if b.sku == target_sku]
        matching_orders = [o.model_dump() for o in self.dataset.orders if o.sku == target_sku]

        parent_boms = []
        for item in self.dataset.items:
            for child in item.bom_components:
                if child.child_sku == target_sku:
                    parent_boms.append({"parent_sku": item.sku, "parent_item_id": item.item_id, "qty_required": child.qty_per_parent})

        total_on_hand = sum(b.on_hand_qty for b in self.dataset.balances if b.sku == target_sku)
        total_reserved = sum(b.reserved_qty for b in self.dataset.balances if b.sku == target_sku)

        return {
            "sku": target_sku,
            "item_details": matching_items,
            "net_available_stock": total_on_hand - total_reserved,
            "total_on_hand": total_on_hand,
            "total_reserved": total_reserved,
            "used_in_parents": parent_boms,
            "balances": matching_balances,
            "open_orders": matching_orders,
        }

    def search_logs(self, query: str = "", sku: str | None = None, supplier_id: str | None = None, after_date: str | None = None) -> dict[str, Any]:
        q = (query or "").lower().strip()
        matches = []
        for log in self.dataset.logs:
            if sku and log.sku != sku:
                continue
            if supplier_id and log.supplier_id != supplier_id:
                continue
            if after_date and log.recorded_at < after_date:
                continue

            blob = f"{log.log_id} {log.supplier_id} {log.sku or ''} {log.log_type} {log.details} {log.supplier_email_thread or ''} {log.ocr_extracted_cert or ''}".lower()
            if not q or q in blob:
                matches.append(log.model_dump())

        matches.sort(key=lambda x: x.get("recorded_at", ""), reverse=True)
        return {"query": query, "total_matches": len(matches), "returned": len(matches[:15]), "logs": matches[:15]}

    def run_deterministic_check(self, sku: str | None = None) -> dict[str, Any]:
        flags = []
        as_of = self.dataset.as_of_date

        sku_set = {sku} if sku else {b.sku for b in self.dataset.balances}
        for s in sku_set:
            on_hand = sum(b.on_hand_qty for b in self.dataset.balances if b.sku == s)
            reserved = sum(b.reserved_qty for b in self.dataset.balances if b.sku == s)
            avail = on_hand - reserved
            if avail < 0:
                flags.append({"type": "negative_available_stock", "sku": s, "net_available": avail, "on_hand": on_hand, "reserved": reserved})

        for order in self.dataset.orders:
            if sku and order.sku != sku:
                continue
            if order.status in ("open", "in_progress") and order.due_or_eta_date < as_of:
                flags.append({"type": "past_due_order", "order_id": order.order_id, "sku": order.sku, "due_date": order.due_or_eta_date, "as_of": as_of})

        return {"as_of_date": as_of, "flag_count": len(flags), "flags": flags}

    def dispatch(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if tool_name == "get_record_by_id":
            return self.get_record_by_id(arguments.get("record_id", ""))
        elif tool_name == "trace_bom_and_stock":
            return self.trace_bom_and_stock(arguments.get("sku", ""))
        elif tool_name == "search_logs":
            return self.search_logs(
                query=arguments.get("query", ""),
                sku=arguments.get("sku"),
                supplier_id=arguments.get("supplier_id"),
                after_date=arguments.get("after_date"),
            )
        elif tool_name == "run_deterministic_check":
            return self.run_deterministic_check(sku=arguments.get("sku"))
        return {"error": f"Unknown tool: {tool_name}"}
