#!/usr/bin/env python3
"""One-case entry point for editable apparatus and technical-route figures."""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lib.caseio import find_graph, load_case  # noqa: E402
from lib.evidence import verify_evidence  # noqa: E402
from lib.export import export_figure  # noqa: E402
from lib.fonts import check_coverage, discover_font  # noqa: E402
from lib.inventory import inventory_sources  # noqa: E402
from lib.probe import probe_environment  # noqa: E402
from lib.review import verify_visual_review  # noqa: E402
from lib.source_edit import apply_source_edits  # noqa: E402
from lib.svg import render_figure  # noqa: E402
from lib.verify import verify_edit, verify_graph, write_verification  # noqa: E402

FILE_ALIASES = {
    "editable_source": "figure.svg", "source_file": "figure.svg", "editable_svg": "figure.svg",
    "figure": "figure.svg", "figure_file": "figure.svg", "figure_svg": "figure.svg", "svg": "figure.svg",
    "svg_file": "figure.svg", "diagram": "figure.svg", "apparatus_diagram": "figure.svg",
    "apparatus_svg": "figure.svg", "technical_route": "figure.svg", "route_svg": "figure.svg",
    "pdf": "figure.pdf", "pdf_file": "figure.pdf", "figure_pdf": "figure.pdf",
    "png": "figure.png", "png_file": "figure.png", "figure_png": "figure.png",
    "preview_png": "figure.png", "image_png": "figure.png",
    "graph": "graph.json", "graph_json": "graph.json", "model": "graph.json", "model_json": "graph.json",
    "parts": "parts.json", "parts_json": "parts.json", "components": "parts.json", "components_json": "parts.json",
    "pipes": "pipes.json", "pipes_json": "pipes.json", "connections": "pipes.json", "flows": "pipes.json",
    "steps": "steps.json", "steps_json": "steps.json", "procedure": "steps.json", "procedure_steps": "steps.json",
    "steps_md": "steps.md", "steps_markdown": "steps.md",
    "route": "route.json", "route_json": "route.json", "technical_route_json": "route.json",
    "element_map": "element_map.json", "element_map_json": "element_map.json",
    "evidence_report_file": "evidence_report.json", "render_record_file": "render_record.json",
    "validation_report": "verification_summary.json", "verification_summary": "verification_summary.json",
    "verification_summary_file": "verification_summary.json",
    "edit_report_file": "edit_report.json", "change_log_file": "change_log.json",
    "visual_review_file": "visual_review.json", "source_inventory_file": "source_inventory.json",
    "original_source": "source_original.svg",
}


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8", newline="\n")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def as_records(values: Any, default_field: str, blocking: bool | None = None) -> list[dict[str, Any]]:
    if not values:
        return []
    raw_items = values if isinstance(values, list) else [values]
    records = []
    for raw in raw_items:
        item = copy.deepcopy(raw) if isinstance(raw, dict) else {default_field: str(raw)}
        if blocking is not None:
            item.setdefault("blocking", blocking)
        records.append(item)
    return records


def prepare_graph(raw: dict[str, Any]) -> dict[str, Any]:
    """Normalize evidence aliases without inferring scientific content."""
    graph = copy.deepcopy(raw)
    raw_evidence = graph.get("evidence") or []
    if isinstance(raw_evidence, dict):
        evidence = []
        for key, value in raw_evidence.items():
            item = dict(value) if isinstance(value, dict) else {"quote": str(value)}
            item.setdefault("id", key)
            evidence.append(item)
    elif isinstance(raw_evidence, list):
        evidence = [dict(item) if isinstance(item, dict) else {"quote": str(item)} for item in raw_evidence]
    else:
        evidence = []
    graph["evidence"] = evidence
    used = {str(item.get("id")) for item in evidence if item.get("id")}

    def attach(obj: dict[str, Any], field: str = "evidence_id") -> None:
        if obj.get(field):
            return
        reference = obj.get("source") if obj.get("source") is not None else obj.get("evidence")
        if isinstance(reference, dict):
            evidence_id = str(reference.get("id") or f"ev-auto-{len(evidence) + 1:03d}")
            if evidence_id not in used:
                item = copy.deepcopy(reference)
                item["id"] = evidence_id
                evidence.append(item)
                used.add(evidence_id)
            obj[field] = evidence_id
        elif isinstance(reference, str) and reference in used:
            obj[field] = reference

    for collection in (graph.get("parts") or [], graph.get("pipes") or [], graph.get("steps") or [], graph.get("edits") or []):
        for obj in collection:
            if isinstance(obj, dict):
                attach(obj)
    for phase in (graph.get("route") or {}).get("phases") or []:
        if not isinstance(phase, dict):
            continue
        attach(phase)
        for field in ("methods", "outputs"):
            for obj in phase.get(field) or []:
                if isinstance(obj, dict):
                    attach(obj)
        for field in ("goal", "milestone"):
            value = phase.get(field)
            if isinstance(value, dict):
                attach(value)
                if value.get("evidence_id"):
                    phase[f"{field}_evidence_id"] = value["evidence_id"]
    for dependency in (graph.get("route") or {}).get("dependencies") or []:
        if isinstance(dependency, dict):
            attach(dependency)
    return graph


def base_result(data: dict[str, Any]) -> dict[str, Any]:
    missing = as_records(data.get("missing_information") or [], "reason", blocking=True)
    return {
        "case_id": data["case_id"], "parse": data["parse"],
        "case_status": "blocked" if missing else "incomplete",
        "artifact": {"editable_source": "missing_information: figure.svg", "exports": [],
                     "preview": "missing_information: figure.png"},
        "evidence": [], "verification": [], "change_log": [],
        "missing_information": missing, "uncertainty": [],
        "contract_fields": data.get("contract_keys") or [],
    }


def current_file(name: str, result: dict[str, Any], out: Path) -> str | None:
    path = out / name
    if not path.is_file():
        return None
    artifact = result.get("artifact") or {}
    if name == "figure.svg" and artifact.get("editable_source") == name:
        return name
    if name in ("figure.pdf", "figure.png") and name in (artifact.get("exports") or []):
        return name
    return name if name in (result.get("data_files") or []) else None


def alias_value(key: str, result: dict[str, Any], out: Path) -> Any:
    if key in FILE_ALIASES:
        return current_file(FILE_ALIASES[key], result, out)
    preview = (result.get("artifact") or {}).get("preview")
    aliases = {
        "preview": preview if preview == "figure.png" and current_file("figure.png", result, out) else None,
        "exports": (result.get("artifact") or {}).get("exports") or None,
        "artifact": result.get("artifact"), "artifacts": result.get("artifact"),
        "sources": result.get("evidence"), "source_records": result.get("evidence"),
        "main_result": result.get("main_result"), "result": result.get("main_result"),
        "render_record": result.get("render_record"), "edit_report": result.get("edit_report"),
        "visual_review": result.get("visual_review"), "source_inventory": result.get("source_inventory"),
        "validation": result.get("verification"), "uncertainty": result.get("uncertainty"),
        "status": result.get("case_status"), "ok": result.get("case_status") == "complete",
    }
    return aliases.get(key)


def mirror_contract(result: dict[str, Any], graph: dict[str, Any], keys: list[str], out: Path) -> None:
    supplied = graph.get("contract_values") if isinstance(graph.get("contract_values"), dict) else {}
    protected = {"case_id", "parse", "case_status", "verification", "missing_information", "evidence", "change_log"}
    authoritative_artifacts = set(FILE_ALIASES) | {"preview", "exports", "artifact", "artifacts"}
    for key in keys:
        if key in result and result[key] is not None:
            continue
        if key in supplied and key not in protected and key not in authoritative_artifacts and supplied[key] not in (None, ""):
            result[key] = supplied[key]
            continue
        value = alias_value(key, result, out)
        if value is not None and value != "":
            result[key] = value
        else:
            reason = f"No verified value is available for required output_contract field '{key}'. Supply non-artifact fields through graph.contract_values."
            result[key] = {"status": "missing_information", "field": key, "reason": reason}
            result["missing_information"].append({"field": key, "reason": reason,
                                                  "blocking": key not in authoritative_artifacts})


def finalize(result: dict[str, Any], graph: dict[str, Any], keys: list[str], out: Path, started: float) -> None:
    started_wall = result.pop("_started_wall", time.time())
    mirror_contract(result, graph, keys, out)
    result["missing_information"] = list({json.dumps(item, sort_keys=True, ensure_ascii=False): item
                                           for item in result["missing_information"]}.values())
    input_blocked = any(item.get("blocking") is True for item in result["missing_information"])
    unresolved_critical = [item for item in result.get("verification", [])
                           if item.get("result") in ("fail", "not_checked") and item.get("critical", True)]
    for check in unresolved_critical:
        result["missing_information"].append({"field": "verification", "check": check.get("check"),
                                              "reason": str(check.get("detail") or check.get("result"))[:800],
                                              "blocking": False})
    result["missing_information"] = list({json.dumps(item, sort_keys=True, ensure_ascii=False): item
                                           for item in result["missing_information"]}.values())
    execution_failed = result.get("case_status") == "failed"
    result["case_status"] = ("failed" if execution_failed else "blocked" if input_blocked else
                             "incomplete" if result["missing_information"] or unresolved_critical else "complete")
    for key in keys:
        if key == "status":
            result[key] = result["case_status"]
        elif key == "ok":
            result[key] = result["case_status"] == "complete"
    result["runtime"] = {"entry_seconds": round(time.monotonic() - started, 3),
                         "scientific_status": "Deterministic checks only; source interpretation remains agent-reviewed."}
    manifest = {"case_id": result["case_id"], "files": {}}
    for path in sorted(out.rglob("*")):
        if path.is_file() and path.name not in ("result.json", "manifest.json") and path.stat().st_mtime >= started_wall - 0.01:
            manifest["files"][str(path.relative_to(out))] = {"bytes": path.stat().st_size, "sha256": sha256(path)}
    write_json(out / "manifest.json", manifest)
    write_json(out / "result.json", result)


def graph_texts(graph: dict[str, Any], out: Path) -> list[str]:
    values = []
    keys = {"title", "name", "text", "goal", "milestone", "medium", "label", "kind"}

    def visit(value: Any) -> None:
        if isinstance(value, dict):
            for key, child in value.items():
                if key in keys and isinstance(child, str):
                    values.append(child)
                elif isinstance(child, (dict, list)):
                    visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)
    visit(graph)
    if (out / "figure.svg").is_file():
        try:
            values.extend(text for text in ET.parse(out / "figure.svg").getroot().itertext() if text.strip())
        except Exception:
            pass
    return values


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", required=True, help="Input case.json")
    parser.add_argument("--out", required=True, help="Output directory for one case")
    parser.add_argument("--graph", help="Agent-authored source-bound graph.json")
    parser.add_argument("--style", help="Optional style JSON override")
    parser.add_argument("--font", help="Optional preferred font family or font file")
    args = parser.parse_args(argv)
    started = time.monotonic()
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    data = load_case(args.case)
    result = base_result(data)
    result["_started_wall"] = time.time()
    write_json(out / "result.json", result)
    graph: dict[str, Any] = {}
    pre_checks: list[dict[str, Any]] = []
    graph_path: Path | None = None
    try:
        try:
            probe_environment(out)
        except Exception as exc:
            write_json(out / "probe.json", {"status": "failed", "reason": f"{type(exc).__name__}: {exc}"})
            pre_checks.append({"check": "runtime probe", "result": "warning", "critical": False,
                               "detail": f"Probe failed without stopping case processing: {exc}"})
        try:
            inventory = inventory_sources(data["base_dir"], out)
            result["source_inventory"] = inventory.get("summary", {})
            if inventory.get("summary", {}).get("warning_count"):
                pre_checks.append({"check": "source inventory metadata", "result": "warning", "critical": False,
                                   "detail": "Some optional file metadata could not be read; see source_inventory.json."})
        except Exception as exc:
            pre_checks.append({"check": "source inventory", "result": "warning", "critical": False,
                               "detail": f"Inventory failed without stopping source reading: {exc}"})
        graph_path = Path(args.graph).resolve() if args.graph else None
        if graph_path is None:
            candidate = Path("/app/work/graph.json")
            if candidate.is_file():
                graph_path = candidate
        if graph_path is not None:
            raw_graph = json.loads(graph_path.read_text(encoding="utf-8-sig"))
            if not isinstance(raw_graph, dict):
                raise ValueError("graph.json root must be an object")
            graph_source = str(graph_path)
        else:
            raw_graph = find_graph(data["case"])
            graph_source = "case.json embedded graph" if raw_graph is not None else "missing"
        if raw_graph is None:
            result["missing_information"].append({"field": "graph.json", "blocking": True, "reason": "No source-bound graph was supplied. The agent must extract parts, pipes, steps or route phases from the actual materials."})
            finalize(result, graph, data["contract_keys"], out, started)
            return 0
        graph = prepare_graph(raw_graph)
        graph["case_id"] = data["case_id"]
        brief = {"case_id": data["case_id"], "task_file": str(data["task_path"]) if data["task_path"] else None,
                 "contract_fields": data["contract_keys"], "canvas": graph.get("canvas") or {},
                 "language": graph.get("language") or "source", "exports": ["figure.svg", "figure.pdf", "figure.png"],
                 "graph_source": graph_source}
        write_json(out / "brief.json", brief)
        result["missing_information"].extend(as_records(graph.get("missing_information"), "reason", blocking=False))
        result["uncertainty"] = as_records(graph.get("uncertainty"), "reason")

        evidence, evidence_report = verify_evidence(graph.get("evidence") or [], data["base_dir"], out)
        result["evidence"] = evidence
        font = discover_font(args.font or graph.get("font"))
        style_path = Path(args.style).resolve() if args.style else ROOT / "templates" / "style.json"
        style = json.loads(style_path.read_text(encoding="utf-8")) if style_path.is_file() else {}
        if isinstance(graph.get("style"), dict):
            style.update(graph["style"])

        if graph.get("source_svg") is not None:
            edit_report = apply_source_edits(graph, data["base_dir"], out)
            normalized = graph
            export = export_figure(out / "figure.svg", out)
            checks = verify_edit(edit_report, export, evidence_report, graph, out)
            result["edit_report"] = {k: v for k, v in edit_report.items() if k not in ("changes",)}
            result["change_log"] = [{key: value for key, value in change.items() if key not in ("before", "after")}
                                    for change in edit_report.get("changes", [])]
            result["main_result"] = {"editable_figure": "figure.svg", "edit_report": "edit_report.json",
                                     "applied_edits": edit_report.get("applied", 0)}
        else:
            if not graph.get("parts") and not (graph.get("route") or {}).get("phases"):
                result["missing_information"].append({"field": "graph.parts|graph.route.phases", "blocking": True, "reason": "No scientific entities or route phases were supplied; rendering an empty figure would be misleading."})
                finalize(result, graph, data["contract_keys"], out, started)
                return 0
            normalized = render_figure(graph, out, font, style)
            export = export_figure(out / "figure.svg", out)
            checks = verify_graph(normalized, export, evidence_report, out)
            result["render_record"] = normalized.get("render_record")
            result["data_files"] = ["parts.json", "pipes.json", "steps.json", "steps.md", "route.json",
                                    "element_map.json", "render_record.json"]
            counts = {"parts": len(normalized.get("parts") or []), "pipes": len(normalized.get("pipes") or []),
                      "steps": len(normalized.get("steps") or []),
                      "route_phases": len((normalized.get("route") or {}).get("phases") or [])}
            result["main_result"] = {"editable_figure": "figure.svg", "graph": "graph.json", **counts,
                                     "exports": ["figure.svg", "figure.pdf", "figure.png"],
                                     "summary": f"Generated one layered editable figure with {counts['parts']} parts, {counts['pipes']} directed pipes, {counts['steps']} continuously numbered steps, and {counts['route_phases']} route phases.",
                                     "how_to_edit": "Edit graph.json and rerun the same command, or use source_svg plus ID-addressed edits for a supplied SVG. See element_map.json for stable object IDs."}
            result["change_log"] = as_records(graph.get("change_log"), "change") + [
                {"file": "figure.svg", "change": "Generated layered SVG, orthogonal pipes, continuous steps and phase swimlanes from the same normalized graph.",
                 "reason": "Deterministic rendering preserves shared identifiers and source evidence."}
            ]
        if graph.get("source_svg") is None:
            write_json(out / "change_log.json", result["change_log"])
            result["data_files"].append("change_log.json")
        result["data_files"] = list(dict.fromkeys((result.get("data_files") or []) + [
            "graph.json", "evidence.json", "evidence_report.json", "source_inventory.json",
            "font_record.json", "verification_summary.json", "visual_review.json",
        ] + (["edit_report.json", "change_log.json", "source_original.svg"] if graph.get("source_svg") is not None else [])))
        visual_check, visual_record = verify_visual_review(graph, out)
        checks.append(visual_check)
        result["visual_review"] = visual_record
        coverage = check_coverage(font, graph_texts(normalized, out))
        font["coverage"] = coverage
        checks.append({"check": "font glyph coverage", "result": coverage["result"], "critical": True,
                       "detail": coverage.get("detail") or json.dumps(coverage, ensure_ascii=False)})
        for check in pre_checks + checks:
            if check.get("result") == "warning":
                result["uncertainty"].append({"check": check.get("check"), "reason": check.get("detail")})
        result["verification"] = pre_checks + checks
        result["artifact"] = export["artifact"]
        result["font"] = font
        write_json(out / "font_record.json", font)
        result["source_version"] = graph.get("source_version") or data["case"].get("source_version") or data["case"].get("version") or sha256(Path(args.case).resolve())
        result["reproduce"] = {"command": f"python3 {ROOT / 'run.py'} --case {Path(args.case).resolve()} --out {out}" + (f" --graph {graph_path}" if graph_path else ""),
                               "graph_sha256": sha256(graph_path) if graph_path and graph_path.is_file() else None}
        write_json(out / "graph.json", normalized)
        write_verification(result["verification"], out)
        finalize(result, graph, data["contract_keys"], out, started)
    except Exception as exc:
        result["case_status"] = "failed"
        result["execution"] = {"status": "failed", "error": f"{type(exc).__name__}: {exc}"}
        result["verification"] = pre_checks + result.get("verification", []) + [
            {"check": "execution exception", "result": "fail", "critical": True,
             "detail": f"{type(exc).__name__}: {exc}"}]
        result["missing_information"].append({"field": "execution", "blocking": False, "reason": f"{type(exc).__name__}: {exc}"})
        try:
            finalize(result, graph, data.get("contract_keys") or [], out, started)
        except Exception as final_exc:
            result["case_status"] = "failed"
            result["missing_information"].append({"field": "result.json", "blocking": True, "reason": str(final_exc)})
            write_json(out / "result.json", result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
