# ERP-to-Savant Schema Mapping (`docs/schema_mapping.md`)

This document outlines how a Forward Deployed Engineer (FDE) maps external ERP, WMS, or QMS exports into `OperationsDataset` (`src/schemas.py`) so `src/packet_builder.py` can assemble a single-pass context packet for `subq-savant-1.4`.

> **Current Repository Scope:** Live extraction connectors to SAP, Oracle, NetSuite, or open-source ERPs are a **deployment blueprint**—not an active integration in this repository. Current runs use `scripts/generate_dataset.py` to generate deterministic synthetic fixtures.

---

## 1. Field-Level Mapping Reference

### `ItemRecord` & `BomComponent` (`items`)
| Target Field | Typical Source | Notes |
| :--- | :--- | :--- |
| `item_id` | Internal/ERP item key (e.g., `MARA-MATNR` or internal ID) | Must remain unique across the packet |
| `sku` | Part number / SKU string | Join key referenced by `balances`, `orders`, `logs`, and BOMs |
| `item_type` | Mapped to `raw_material`, `subassembly`, `finished_good`, or `consumable` | Normalize source item categories/types |
| `uom` | Base unit of measure (`MEINS` / unit) | Keep units explicit; flag conversions if mixed in source data |
| `spec_summary` | Engineering spec, tolerance, or rating summary | Include temperature, pressure, or environmental limits |
| `compliance_notes` | Regulatory/RoHS/UL/chemical restrictions | Critical for catching spec and RFQ conflicts |
| `bom_components` | BOM explosion (`STPO` / `alternate_skus`) | List `child_sku`, `qty_per_parent`, `uom`, and approved `alternate_skus` |

### `InventoryBalance` (`balances`)
| Target Field | Typical Source | Notes |
| :--- | :--- | :--- |
| `balance_id` | Unique lot/location balance ID | Used for exact citations in findings |
| `sku` | Part SKU | Matches `ItemRecord.sku` |
| `location_id` | Plant / warehouse / storage location (`LGORT` / subinventory) | Enables cross-facility imbalance detection |
| `lot_id` | Batch / lot identifier (`CHARG` / lot number) | Ties stock to quality and inspection records |
| `on_hand_qty` | Physical on-hand quantity | Numeric (`float`) |
| `reserved_qty` | Committed/allocated quantity | Used with `on_hand_qty` to check net availability |
| `inbound_qty` | Open in-transit / expected inbound quantity | Numeric (`float`) |
| `expiry_or_review_date` | Shelf-life, retest, or review date (`YYYY-MM-DD` or `null`) | Optional |

### `OrderRecord` (`orders`)
| Target Field | Typical Source | Notes |
| :--- | :--- | :--- |
| `order_id` | PO, Work Order, Transfer Order, or Sales/Fulfillment Order ID | Cited in cascade and due-date findings |
| `order_type` | `purchase_order`, `build_work_order`, `transfer_order`, or `customer_fulfillment` | Map ERP document/order types |
| `sku` | Ordered or built SKU | Matches `ItemRecord.sku` |
| `counterparty_or_facility` | Vendor ID, customer ID, or target plant/warehouse | Context for fulfillment/build ownership |
| `status` | `open`, `in_progress`, `pending`, etc. | Used in `compute_deterministic_flags()` |
| `quantity` | Order quantity | Numeric (`float`) |
| `due_or_eta_date` | Required delivery date or expected arrival (`YYYY-MM-DD`) | Compared against `as_of_date` |
| `notes` | SLA/penalty clauses, dependencies, or planner notes | Free text |

### `SupplierQualityLog` (`logs`)
| Target Field | Typical Source | Notes |
| :--- | :--- | :--- |
| `log_id` | Unique log/event ID | Cited in findings |
| `supplier_id` | Vendor ID (`LIFNR` / vendor code) | Links logs to supplier |
| `sku` | Related SKU (`str | None`) | Optional when log is vendor-wide |
| `log_type` | `rfq_quote`, `lead_time_update`, `inspection_result`, `compliance_check`, or `incident_note` | Normalize event types |
| `recorded_at` | Timestamp or date (`YYYY-MM-DD`) | Used to resolve chronological conflicts (latest wins) |
| `details` | Concise summary of the event | Primary structured/text summary |
| `supplier_email_thread` | Raw email thread (`str | None`) | Optional unstructured narrative |
| `ocr_extracted_cert` | OCR text from COA/inspection scan (`str | None`) | Optional; flag low confidence or missing sign-offs |

---

## 2. FDE Onboarding Checklist for Live Data
1. **Audit ID & UOM consistency first:** Unmapped alternate part numbers, missing UOM conversions, and duplicate lot IDs cause silent join misses.
2. **Preserve timestamps for conflict resolution:** Keep `recorded_at` accurate so newer revisions or delays supersede older notices.
3. **Treat OCR and unposted docs as provisional:** Surface unverified certificates or missing approvals in `missing_data_gaps` rather than clearing lots automatically.
