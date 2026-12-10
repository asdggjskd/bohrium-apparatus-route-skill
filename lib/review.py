"""Bind an Agent's visual review to the actual current PNG bytes.

Absence of a claimed review is reported as ``not_checked`` and does not block an
otherwise complete deterministic result.  Once an Agent claims ``reviewed: true``
the claim is critical: the hash must match the current PNG, all four observations
must be present, and no blocking defect may remain.  This keeps a single-pass
runtime honest without turning an optional audit into a hidden completion gate.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

OBSERVATION_KEYS = ("source_consistency", "direction", "labels", "layout")


def verify_visual_review(graph: dict[str, Any], out_dir: str | Path) -> tuple[dict[str, Any], dict[str, Any]]:
    out = Path(out_dir)
    review = graph.get("visual_review")
    review = dict(review) if isinstance(review, dict) else {}
    claimed = review.get("reviewed") is True
    png = out / "figure.png"
    actual_hash = hashlib.sha256(png.read_bytes()).hexdigest() if png.is_file() else None
    observations = review.get("observations") if isinstance(review.get("observations"), dict) else {}
    missing_observations = [key for key in OBSERVATION_KEYS
                            if not str(observations.get(key) or "").strip()]
    defects = review.get("remaining_defects") or []
    if not isinstance(defects, list):
        defects = [{"description": str(defects), "blocking": True}]
    blocking_defects = [item for item in defects
                        if not isinstance(item, dict) or item.get("blocking", True) is not False]
    problems = []
    if claimed:
        if not actual_hash:
            problems.append("No current figure.png is available for the claimed review")
        elif review.get("png_sha256") != actual_hash:
            problems.append("visual_review.png_sha256 does not match the current figure.png; review the newly rendered preview")
        if missing_observations:
            problems.append("Missing observations: " + ", ".join(missing_observations))
        if blocking_defects:
            problems.append("Unresolved blocking visual defects remain")
    result = "fail" if problems else "pass" if claimed else "not_checked"
    record = {
        "reviewed": claimed,
        "artifact": "figure.png",
        "declared_png_sha256": review.get("png_sha256"),
        "actual_png_sha256": actual_hash,
        "observations": {key: str(observations.get(key) or "") for key in OBSERVATION_KEYS},
        "remaining_defects": defects,
        "result": result,
        "problems": problems,
        "policy": ("A claimed review is verified against current PNG bytes and blocks completion when invalid. "
                   "Without reviewed=true this is not_checked and non-blocking; no visual inspection is claimed. "
                   "Programmatic checks never certify scientific interpretation."),
    }
    (out / "visual_review.json").write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n",
                                            encoding="utf-8", newline="\n")
    if result == "pass":
        detail = "Current PNG hash matches the Agent's source, direction, label, and layout observations."
    elif result == "fail":
        detail = "; ".join(problems)
    else:
        detail = "No Agent visual review was claimed. Deterministic checks passed independently; visual inspection remains available as an optional second pass."
    check = {"check": "agent visual review of current PNG", "result": result, "critical": claimed,
             "detail": detail}
    return check, record
