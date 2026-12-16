"""Conditional human-in-the-loop (HITL) gate.

The gate decides whether an investigation result may be auto-cleared or must be
reviewed by a human operator. It is deliberately fail-closed: missing,
malformed, or ungrounded evidence always routes to human review.
"""

from __future__ import annotations

from typing import Any

from src.env_loader import resolve_confidence_threshold


def _normalized_confidence(raw: Any) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    if value != value:  # NaN
        return None
    return max(0.0, min(1.0, value))


def _gaps_present(gaps: Any) -> bool:
    """Any non-empty gap representation counts, including legacy strings."""
    if gaps is None:
        return False
    if isinstance(gaps, str):
        return bool(gaps.strip())
    if isinstance(gaps, (list, tuple, set, dict)):
        return len(gaps) > 0
    return bool(gaps)


def evaluate_hitl_gate(
    inv_serial: Any,
    threshold: float | None = None,
) -> tuple[bool, str]:
    """Returns ``(hitl_required, reason)`` for a serialized investigation result.

    A result is auto-clear eligible only when it is explicitly ``verified``,
    has at least one grounded record ID, no remaining gaps, no failed tool
    hops, and a calibrated confidence at or above the configured threshold.
    """
    if not isinstance(inv_serial, dict):
        return True, "HITL Required: Investigation result is not a structured object."

    report = inv_serial.get("report")
    if not isinstance(report, dict):
        return True, "HITL Required: No structured verification report was produced."

    report_status = str(report.get("status") or "insufficient_data")
    gaps = report.get("remaining_gaps")
    if gaps is None:
        gaps = report.get("remaining_data_gaps")
    has_gaps = _gaps_present(gaps)

    if report_status == "insufficient_data":
        return (
            True,
            "HITL Required: Missing or unverified records/certificates detected - human verification needed before action.",
        )
    if has_gaps:
        return (
            True,
            "HITL Required: Remaining evidence gaps were reported - human verification needed before action.",
        )
    if report_status == "conflict_confirmed":
        return (
            True,
            "HITL Required: Confirmed cross-record or chronological conflict - human sign-off recommended on remediation plan.",
        )
    if report_status != "verified":
        return (
            True,
            f"HITL Required: Unrecognized investigation status '{report_status}' - human review needed.",
        )

    cited = report.get("verified_cited_ids")
    has_evidence = isinstance(cited, list) and any(str(item).strip() for item in cited)
    if not has_evidence:
        return (
            True,
            "HITL Required: Report claims verification without any grounded record IDs - human review needed.",
        )

    steps_used = inv_serial.get("steps_used")
    if steps_used is None:
        return (
            True,
            "HITL Required: Verification hop count is missing or malformed - human review needed.",
        )
    try:
        steps_value = int(steps_used)
    except (TypeError, ValueError):
        return (
            True,
            "HITL Required: Verification hop count is missing or malformed - human review needed.",
        )
    if steps_value <= 0:
        return (
            True,
            "HITL Required: No verification hops were executed - human review needed.",
        )

    failed_hops = [
        item
        for item in (inv_serial.get("tool_results") or [])
        if isinstance(item, dict)
        and isinstance(item.get("result"), dict)
        and item["result"].get("error")
    ]
    if failed_hops:
        return (
            True,
            f"HITL Required: {len(failed_hops)} tool hop(s) returned errors - human review of the trace needed.",
        )

    confidence = _normalized_confidence(report.get("confidence"))
    if confidence is None:
        return (
            True,
            "HITL Required: No calibrated confidence was reported - human review needed.",
        )

    effective_threshold = (
        resolve_confidence_threshold()
        if threshold is None
        else max(0.0, min(1.0, float(threshold)))
    )
    if confidence < effective_threshold:
        return (
            True,
            f"HITL Required: Model confidence {confidence:.2f} is below the {effective_threshold:.2f} threshold - human review of evidence recommended.",
        )

    return (
        False,
        "HITL Optional (Auto-Clear Eligible): Evidence verified with no remaining gaps - fast-track possible or log optional note.",
    )
