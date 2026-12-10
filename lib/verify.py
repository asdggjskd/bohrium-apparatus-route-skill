"""Deterministic scientific-graph, edit, and export checks."""
from __future__ import annotations

import json
import math
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from .svg import orthogonal_conflict


def _check(name: str, result: str, detail: str, critical: bool = True) -> dict[str, Any]:
    return {"check": name, "result": result, "detail": detail, "critical": critical}


def _intersects(a: list[float], b: list[float], part: dict[str, Any]) -> bool:
    eps = 1e-6
    left, right = float(part["x"]), float(part["x"] + part["w"])
    top, bottom = float(part["y"]), float(part["y"] + part["h"])
    x1, y1, x2, y2 = map(float, (a[0], a[1], b[0], b[1]))
    if abs(y1 - y2) <= eps:
        return top + eps < y1 < bottom - eps and min(max(x1, x2), right) - max(min(x1, x2), left) > eps
    if abs(x1 - x2) <= eps:
        return left + eps < x1 < right - eps and min(max(y1, y2), bottom) - max(min(y1, y2), top) > eps
    return True


def _coverage(graph: dict[str, Any]) -> tuple[int, list[str], list[tuple[str, str]]]:
    total = 0
    missing: list[str] = []
    references: list[tuple[str, str]] = []

    def item(kind: str, identifier: Any, evidence_id: Any) -> None:
        nonlocal total
        total += 1
        label = f"{kind}:{identifier}"
        if evidence_id:
            references.append((label, str(evidence_id)))
        else:
            missing.append(label)

    for part in graph.get("parts") or []:
        item("part", part.get("id"), part.get("evidence_id"))
        for interface in part.get("interfaces") or []:
            item("interface", f"{part.get('id')}.{interface.get('id')}",
                 interface.get("evidence_id") or part.get("evidence_id"))
    for pipe in graph.get("pipes") or []:
        item("pipe", pipe.get("id"), pipe.get("evidence_id"))
    for step in graph.get("steps") or []:
        item("step", step.get("no"), step.get("evidence_id"))
    route = graph.get("route") or {}
    for phase in route.get("phases") or []:
        item("phase", phase.get("id"), phase.get("evidence_id"))
        for field in ("methods", "outputs"):
            for child in phase.get(field) or []:
                item(field[:-1], child.get("id"), child.get("evidence_id"))
        for field in ("goal", "milestone"):
            item(field, phase.get("id"), phase.get(f"{field}_evidence_id"))
    for dependency in route.get("dependencies") or []:
        item("dependency", dependency.get("id"), dependency.get("evidence_id"))
    return total, missing, references


def _reference_problems(references: list[tuple[str, str]], evidence: dict[str, Any]) -> list[str]:
    by_id = evidence.get("by_id") or {}
    return [f"{label}->{evidence_id}" for label, evidence_id in references
            if evidence_id not in by_id or (by_id[evidence_id] or {}).get("result") != "pass"]


def _with_export_checks(checks: list[dict[str, Any]], export: dict[str, Any]) -> None:
    for item in export.get("verification") or []:
        # An unavailable font inspector is honest and non-blocking; a detected
        # embedding failure is blocking because the requirement was actually checked.
        critical = item["check"] != "font embedded in PDF" or item.get("result") == "fail"
        checks.append({**item, "critical": critical})


def _same_point(a: Any, b: Any) -> bool:
    try:
        return math.isclose(float(a[0]), float(b[0]), abs_tol=1e-5) and math.isclose(float(a[1]), float(b[1]), abs_tol=1e-5)
    except (TypeError, ValueError, IndexError):
        return False


def verify_graph(graph: dict[str, Any], export: dict[str, Any], evidence: dict[str, Any], out_dir: str | Path) -> list[dict[str, Any]]:
    parts = graph.get("parts") or []
    pipes = graph.get("pipes") or []
    steps = graph.get("steps") or []
    route = graph.get("route") or {}
    record = graph.get("render_record") or {}
    part_by_id = {part.get("id"): part for part in parts}
    checks: list[dict[str, Any]] = []
    phases = route.get("phases") or []
    checks.append(_check("scientific content present", "pass" if parts or phases else "fail",
                         f"parts={len(parts)}, phases={len(phases)}"))

    connected = {endpoint for pipe in pipes for endpoint in (pipe.get("from_part"), pipe.get("to_part")) if endpoint}
    used_interfaces = []
    implicit = []
    for pipe in pipes:
        for endpoint in ("from", "to"):
            part = part_by_id.get(pipe.get(f"{endpoint}_part"))
            interface_id = pipe.get(f"{endpoint}_interface")
            interface = next((i for i in (part or {}).get("interfaces", []) if i.get("id") == interface_id), None)
            if interface is not None:
                used_interfaces.append((pipe, endpoint, part, interface))
                if interface.get("implicit"):
                    implicit.append(f"{pipe.get('id')}:{endpoint}={part.get('id')}.{interface_id}")
            else:
                implicit.append(f"{pipe.get('id')}:{endpoint} unresolved or inferred interface {interface_id!r}")
    checks.append(_check("all connected parts use explicit interfaces", "pass" if pipes and not implicit else "fail" if implicit else "not_applicable",
                         "No implicit, inferred, or unresolved interface on a pipe." if pipes and not implicit else "; ".join(implicit)))
    direction_conflicts = []
    for pipe, endpoint, part, interface in used_interfaces:
        declared = interface.get("direction") or "unknown"
        if (endpoint == "from" and declared == "in") or (endpoint == "to" and declared == "out"):
            direction_conflicts.append(f"{pipe.get('id')}:{endpoint}={part.get('id')}.{interface.get('id')} is declared {declared}")
    checks.append(_check("declared interface directions are consistent", "pass" if not direction_conflicts else "warning",
                         "No pipe contradicts an explicit interface direction." if not direction_conflicts else "Review these declared-direction conflicts; geometry and source checks remain authoritative: " + "; ".join(direction_conflicts), critical=False))

    endpoint_errors: list[str] = []
    orthogonal_errors: list[str] = []
    crossing_errors: list[str] = []
    dangling: list[str] = []
    short_segments: list[str] = []
    pipe_conflicts: list[str] = []
    for pipe in pipes:
        points = pipe.get("points") or []
        start, end = pipe.get("from_absolute"), pipe.get("to_absolute")
        if not points or not start or not end:
            endpoint_errors.append(f"{pipe.get('id')}: no closed routed path")
        else:
            if not (_same_point(points[0], start) and _same_point(points[-1], end)):
                endpoint_errors.append(f"{pipe.get('id')}: path endpoints differ from declared interfaces")
            if pipe.get("arrow") in ("forward", "bidirectional") and not pipe.get("svg_id"):
                dangling.append(str(pipe.get("id")))
        for index in range(max(0, len(points) - 1)):
            a, b = points[index], points[index + 1]
            if index + 2 < len(points):
                adjacent = orthogonal_conflict(a, b, points[index + 1], points[index + 2])
                if adjacent and adjacent.get("type") == "collinear_overlap":
                    pipe_conflicts.append(f"self-backtrack:{pipe.get('id')}[{index},{index + 1}]={adjacent}")
            if abs(a[0] - b[0]) > 1e-5 and abs(a[1] - b[1]) > 1e-5:
                orthogonal_errors.append(f"{pipe.get('id')}[{index}]")
            length = math.hypot(b[0] - a[0], b[1] - a[1])
            if length < 8 - 1e-6:
                short_segments.append(f"{pipe.get('id')}[{index}]={length:.3f}")
            for part in parts:
                if _intersects(a, b, part):
                    crossing_errors.append(f"{pipe.get('id')}[{index}] crosses {part.get('id')}")
            for other_index in range(index + 2, len(points) - 1):
                conflict = orthogonal_conflict(a, b, points[other_index], points[other_index + 1])
                if conflict:
                    pipe_conflicts.append(f"self:{pipe.get('id')}[{index},{other_index}]={conflict}")
    for index, pipe in enumerate(pipes):
        for other in pipes[index + 1:]:
            shared_keys = {(pipe.get(f"{end}_part"), pipe.get(f"{end}_interface")) for end in ("from", "to")} & {
                (other.get(f"{end}_part"), other.get(f"{end}_interface")) for end in ("from", "to")}
            allowed = []
            for key in shared_keys:
                for candidate in (pipe, other):
                    for end in ("from", "to"):
                        if (candidate.get(f"{end}_part"), candidate.get(f"{end}_interface")) == key:
                            allowed.append(candidate.get(f"{end}_absolute"))
            for a_index in range(max(0, len(pipe.get("points") or []) - 1)):
                for b_index in range(max(0, len(other.get("points") or []) - 1)):
                    conflict = orthogonal_conflict(pipe["points"][a_index], pipe["points"][a_index + 1],
                                                   other["points"][b_index], other["points"][b_index + 1], allowed)
                    if conflict:
                        pipe_conflicts.append(f"{pipe.get('id')}[{a_index}] vs {other.get('id')}[{b_index}]={conflict}")
    routing_failure_ids = [item.get("pipe_id") for item in record.get("routing_failures") or []]
    if routing_failure_ids and not endpoint_errors:
        endpoint_errors.extend(f"{pipe_id}: routing failed" for pipe_id in routing_failure_ids)
    checks.append(_check("pipe endpoint closure", "pass" if pipes and not endpoint_errors else "fail" if endpoint_errors else "not_applicable",
                         f"closed={len(pipes)-len(endpoint_errors)}/{len(pipes)}; " + "; ".join(endpoint_errors)))
    checks.append(_check("orthogonal pipe geometry", "pass" if pipes and not orthogonal_errors else "fail" if orthogonal_errors else "not_applicable",
                         "All routed segments are horizontal or vertical." if not orthogonal_errors else "; ".join(orthogonal_errors)))
    checks.append(_check("no pipe crosses a part interior", "pass" if pipes and not crossing_errors else "fail" if crossing_errors else "not_applicable",
                         "No positive-length interior intersection." if not crossing_errors else "; ".join(crossing_errors)))
    checks.append(_check("no unshared pipe crossing or overlap", "pass" if pipes and not pipe_conflicts else "fail" if pipe_conflicts else "not_applicable",
                         "No self-intersection, pipe crossing, T-touch, or collinear overlap outside declared shared interfaces." if not pipe_conflicts else "; ".join(pipe_conflicts)))
    checks.append(_check("no dangling arrow", "pass" if pipes and not dangling and not endpoint_errors else "fail" if dangling or endpoint_errors else "not_applicable",
                         "Every directed pipe has two resolved endpoints." if not dangling and not endpoint_errors else "; ".join(dangling or endpoint_errors)))
    checks.append(_check("orthogonal corner segment length", "pass" if pipes and not short_segments else "fail" if short_segments else "not_applicable",
                         "All segments are at least 8 SVG units." if not short_segments else "; ".join(short_segments)))

    unconnected = [part.get("id") for part in parts if part.get("id") not in connected and not part.get("standalone")]
    checks.append(_check("parts connected or explicitly independent", "pass" if parts and not unconnected else "fail" if unconnected else "not_applicable",
                         "Every part is connected or marked standalone." if not unconnected else "Unconnected: " + ", ".join(map(str, unconnected))))
    part_overlaps = []
    for index, part in enumerate(parts):
        for other in parts[index + 1:]:
            if not (part["x"] + part["w"] <= other["x"] or other["x"] + other["w"] <= part["x"] or
                    part["y"] + part["h"] <= other["y"] or other["y"] + other["h"] <= part["y"]):
                part_overlaps.append(f"{part.get('id')} vs {other.get('id')}")
    checks.append(_check("no part overlap", "pass" if parts and not part_overlaps else "fail" if part_overlaps else "not_applicable",
                         "No part bounding boxes overlap." if not part_overlaps else "; ".join(part_overlaps)))

    special_errors = []
    usage: dict[tuple[Any, Any], list[tuple[Any, Any, Any]]] = {}
    for pipe, endpoint, part, interface in used_interfaces:
        usage.setdefault((part.get("id"), interface.get("id")), []).append((pipe.get("id"), pipe.get("role"), endpoint))
    cardinality_errors = []
    for key, incidents in usage.items():
        if len({item[0] for item in incidents}) <= 1:
            continue
        owner = part_by_id.get(key[0]) or {}
        interface = next((item for item in owner.get("interfaces", []) if item.get("id") == key[1]), {})
        if interface.get("cardinality", "one") != "many":
            cardinality_errors.append(f"{key[0]}.{key[1]} used by {incidents} but cardinality is not many")
    checks.append(_check("shared interfaces declare cardinality many", "pass" if not cardinality_errors else "warning",
                         "No undeclared split/merge interface use." if not cardinality_errors else "Declare cardinality=many or an explicit junction after source review; shared geometry is still checked: " + "; ".join(cardinality_errors), critical=False))
    for pipe in pipes:
        role = pipe.get("role")
        if role not in ("recycle", "waste"):
            continue
        source_key = (pipe.get("from_part"), pipe.get("from_interface"))
        source_part = part_by_id.get(pipe.get("from_part"))
        source_interface = next((i for i in (source_part or {}).get("interfaces", []) if i.get("id") == source_key[1]), None)
        incidents = usage.get(source_key, [])
        if source_interface is None or source_interface.get("implicit") or any(item[0] != pipe.get("id") for item in incidents):
            special_errors.append(f"{pipe.get('id')}: {role} needs an exclusive explicit source outlet; incidents={incidents}")
        if role == "waste":
            target = part_by_id.get(pipe.get("to_part")) or {}
            kind = str(target.get("kind") or "").lower()
            if not target or not (target.get("terminal") or target.get("outlet") or any(token in kind for token in ("waste", "outlet", "sink", "drain", "effluent", "废", "排"))):
                special_errors.append(f"{pipe.get('id')}: waste destination must be a declared waste/outlet part")
    has_special = any(pipe.get("role") in ("recycle", "waste") for pipe in pipes)
    checks.append(_check("recycle and waste have dedicated outlets", "pass" if has_special and not special_errors else "fail" if special_errors else "not_applicable",
                         "Dedicated explicit recycle/waste outlets verified." if has_special and not special_errors else "No recycle/waste pipe declared." if not has_special else "; ".join(special_errors)))

    expected = list(range(1, len(steps) + 1))
    numbers = [step.get("no") for step in steps]
    empty_steps = [str(step.get("no")) for step in steps if not str(step.get("text") or "").strip()]
    checks.append(_check("step numbering continuous", "pass" if steps and numbers == expected and not empty_steps else "fail" if steps else "not_applicable",
                         f"numbers={numbers}; empty={empty_steps}"))
    invalid_refs = []
    pipe_ids = {pipe.get("id") for pipe in pipes}
    for step in steps:
        invalid_refs.extend(f"step {step.get('no')} part {ref}" for ref in step.get("part_ids", []) if ref not in part_by_id)
        invalid_refs.extend(f"step {step.get('no')} pipe {ref}" for ref in step.get("pipe_ids", []) if ref not in pipe_ids)
    checks.append(_check("step object references valid", "pass" if steps and not invalid_refs else "fail" if invalid_refs else "not_applicable",
                         "All step references resolve." if not invalid_refs else "; ".join(invalid_refs)))

    row_order = (route.get("layout") or {}).get("row_order") or []
    swimlane = bool(phases) and all(row in row_order for row in ("goal", "methods", "outputs", "milestone"))
    checks.append(_check("technical route is a phase-method-output swimlane", "pass" if swimlane else "fail" if phases else "not_applicable",
                         f"phases={len(phases)}; rows={row_order}"))
    incomplete_cells = []
    for phase in phases:
        for field in ("goal", "milestone"):
            if not str(phase.get(field) or "").strip():
                incomplete_cells.append(f"{phase.get('id')}.{field}")
        for field in ("methods", "outputs"):
            values = phase.get(field) or []
            if not values or any(not str(item.get("text") or "").strip() for item in values):
                incomplete_cells.append(f"{phase.get('id')}.{field}")
    checks.append(_check("technical route cells populated", "pass" if phases and not incomplete_cells else "fail" if incomplete_cells else "not_applicable",
                         "Every phase has goal, methods, outputs, and milestone." if not incomplete_cells else "; ".join(incomplete_cells)))
    route_failures = record.get("route_failures") or []
    checks.append(_check("route dependency endpoints valid", "pass" if phases and not route_failures else "fail" if route_failures else "not_applicable",
                         "All declared dependencies resolve." if not route_failures else json.dumps(route_failures, ensure_ascii=False)))

    total, missing_coverage, references = _coverage(graph)
    reference_problems = _reference_problems(references, evidence)
    checks.append(_check("scientific elements have evidence references", "pass" if total and not missing_coverage and not reference_problems else "fail",
                         f"elements={total}; missing={missing_coverage}; unknown_or_unverified={reference_problems}"))
    evidence_ok = evidence.get("total", 0) > 0 and evidence.get("failed", 1) == 0 and not evidence.get("duplicate_ids")
    checks.append(_check("evidence quotes verified verbatim", "pass" if evidence_ok else "fail",
                         f"passed={evidence.get('passed', 0)}/{evidence.get('total', 0)}; duplicates={evidence.get('duplicate_ids', [])}; policy=exact locator match"))
    unreviewed = [pipe.get("id") for pipe in pipes if pipe.get("arrow") != "none" and pipe.get("direction_reviewed") is not True]
    checks.append(_check("flow direction reviewed against source", "pass" if pipes and not unreviewed and evidence_ok and not reference_problems else "fail" if pipes else "not_applicable",
                         "Each directed pipe carries direction_reviewed=true and its own verified evidence." if not unreviewed else "Unreviewed: " + ", ".join(map(str, unreviewed))))

    overflow = record.get("overflow") or []
    checks.append(_check("canvas and label overflow", "pass" if not overflow else "fail",
                         "No renderer-detected overflow." if not overflow else json.dumps(overflow, ensure_ascii=False)))
    warnings = record.get("warnings") or []
    checks.append(_check("layout warnings", "warning" if warnings else "pass", "; ".join(warnings) if warnings else "No non-fatal layout warnings.", critical=False))
    _with_export_checks(checks, export)

    svg_path = Path(out_dir) / "figure.svg"
    try:
        root = ET.parse(svg_path).getroot()
        layers = {element.get("id") for element in root.iter() if element.tag.rsplit("}", 1)[-1] == "g"}
        required = {"layer-background", "layer-pipes", "layer-parts", "layer-steps", "layer-route", "layer-labels", "layer-legend"}
        ids = [element.get("id") for element in root.iter() if element.get("id")]
        structure_ok = required <= layers and len(ids) == len(set(ids))
    except Exception as exc:
        structure_ok = False
        layers = str(exc)
    checks.append(_check("layered editable SVG structure", "pass" if structure_ok else "fail", f"layers={sorted(layers) if isinstance(layers, set) else layers}"))
    return checks


def verify_edit(edit: dict[str, Any], export: dict[str, Any], evidence: dict[str, Any], graph: dict[str, Any], out_dir: str | Path) -> list[dict[str, Any]]:
    edits = graph.get("edits") or []
    references = [(f"edit:{index}", str(item.get("evidence_id") or "")) for index, item in enumerate(edits, 1)]
    missing = [label for label, evidence_id in references if not evidence_id]
    reference_problems = _reference_problems([(label, evidence_id) for label, evidence_id in references if evidence_id], evidence)
    unrelated = edit.get("unrelated_changes") or []
    checks = [
        _check("source edit targets resolved", "pass" if edit.get("requested", 0) > 0 and edit.get("applied", 0) > 0 and edit.get("failed", 1) == 0 else "fail",
               f"applied={edit.get('applied', 0)}/{edit.get('requested', 0)}; failures={edit.get('failures', [])}"),
        _check("original editable source retained", "pass" if edit.get("source_sha256") and edit.get("source_preserved_as") else "fail",
               f"source={edit.get('source_file')}; sha256={edit.get('source_sha256')}"),
        _check("unrelated source elements preserved", "pass" if not unrelated else "fail",
               "No unrelated ID-addressed element changed." if not unrelated else json.dumps(unrelated, ensure_ascii=False)),
        _check("edited elements have verified evidence", "pass" if edits and not missing and not reference_problems and evidence.get("failed", 1) == 0 else "fail",
               f"missing={missing}; unknown_or_unverified={reference_problems}; passed={evidence.get('passed', 0)}/{evidence.get('total', 0)}"),
    ]
    geometry_attributes = {"x", "y", "x1", "x2", "y1", "y2", "dx", "dy", "cx", "cy", "r", "rx", "ry", "width", "height", "transform", "d", "points"}
    unreviewed = []
    for index, item in enumerate(edits, 1):
        operation = item.get("op") or item.get("operation")
        geometry = operation in ("move", "remove") or (operation == "set_attribute" and item.get("attribute") in geometry_attributes)
        if geometry and item.get("geometry_reviewed") is not True:
            unreviewed.append(index)
    checks.append(_check("source edit geometry reviewed", "pass" if not unreviewed else "fail",
                         "All geometry-affecting edits were explicitly reviewed; arbitrary SVG intersection checking is not claimed." if not unreviewed else f"Unreviewed edits: {unreviewed}"))
    try:
        root = ET.parse(Path(out_dir) / "figure.svg").getroot()
        groups = [element for element in root.iter() if element.tag.rsplit("}", 1)[-1] == "g"]
        ids = [element.get("id") for element in root.iter() if element.get("id")]
        layered = bool(groups) and len(ids) == len(set(ids))
    except Exception:
        layered = False
    checks.append(_check("edited SVG remains layered with unique IDs", "pass" if layered else "fail",
                         "At least one source group is retained and every id is unique."))
    _with_export_checks(checks, export)
    return checks


def write_verification(checks: list[dict[str, Any]], out_dir: str | Path) -> None:
    summary = {"total": len(checks), "pass": sum(c["result"] == "pass" for c in checks),
               "fail": sum(c["result"] == "fail" for c in checks),
               "warning": sum(c["result"] == "warning" for c in checks),
               "not_applicable": sum(c["result"] == "not_applicable" for c in checks),
               "not_checked": sum(c["result"] == "not_checked" for c in checks), "checks": checks}
    (Path(out_dir) / "verification_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
