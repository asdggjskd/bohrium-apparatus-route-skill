"""Conservative, id-addressed SVG editing with unrelated-node comparison."""
from __future__ import annotations

import hashlib
import io
import json
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from .caseio import resolve_input_file

SAFE_ATTRIBUTES = {
    "x", "y", "x1", "x2", "y1", "y2", "dx", "dy", "cx", "cy", "r", "rx", "ry",
    "width", "height", "fill", "stroke", "stroke-width", "stroke-dasharray", "opacity",
    "transform", "font-size", "font-family", "font-style", "font-weight", "text-anchor",
    "d", "points", "marker-start", "marker-end", "offset",
}


def apply_source_edits(graph: dict[str, Any], base_dir: str | Path, out_dir: str | Path) -> dict[str, Any]:
    base = Path(base_dir)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    locator = graph.get("source_svg")
    if not locator:
        raise ValueError("source_svg is required for source-preserving edit mode")
    source = resolve_input_file(str(locator), base)
    if source is None:
        raise FileNotFoundError(f"Editable source SVG was not found: {locator}")
    original_bytes = source.read_bytes()
    original_hash = hashlib.sha256(original_bytes).hexdigest()
    (out / "source_original.svg").write_bytes(original_bytes)

    namespaces = []
    try:
        for _, item in ET.iterparse(io.BytesIO(original_bytes), events=("start-ns",)):
            if item not in namespaces:
                namespaces.append(item)
        for prefix, uri in namespaces:
            try:
                ET.register_namespace(prefix, uri)
            except ValueError:
                pass
    except ET.ParseError:
        pass
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True, insert_pis=True))
    tree = ET.ElementTree(ET.fromstring(original_bytes, parser=parser))
    root = tree.getroot()
    targeted_ids = {str(edit.get("target") or edit.get("id") or "") for edit in (graph.get("edits") or [])}
    original_by_id: dict[str, list[str]] = {}
    for element in root.iter():
        descendant_ids = {descendant.get("id") for descendant in element.iter() if descendant.get("id")}
        # An ancestor's serialization necessarily includes the requested target;
        # compare only elements outside the targeted subtree.
        if descendant_ids & targeted_ids:
            continue
        if element.get("id"):
            original_by_id.setdefault(element.get("id"), []).append(ET.tostring(element, encoding="unicode"))
    changes: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []

    def targets(element_id: str) -> list[ET.Element]:
        return [element for element in root.iter() if element.get("id") == element_id]

    for index, raw in enumerate(graph.get("edits") or [], 1):
        edit = dict(raw)
        operation = str(edit.get("op") or edit.get("operation") or "")
        target_id = str(edit.get("target") or edit.get("id") or "")
        record = {"index": index, "op": operation, "target": target_id,
                  "reason": str(edit.get("reason") or "Requested source-preserving edit"),
                  "evidence_id": edit.get("evidence_id"),
                  "geometry_reviewed": edit.get("geometry_reviewed", False)}
        matches = targets(target_id)
        if not operation or not target_id:
            failures.append({**record, "error": "Operation and target id are required."})
            continue
        if len(matches) != 1:
            failures.append({**record, "error": f"Expected one id match, found {len(matches)}."})
            continue
        element = matches[0]
        before = ET.tostring(element, encoding="unicode")
        try:
            if "expected_xml" in edit and str(edit["expected_xml"]) != before:
                raise ValueError("expected_xml precondition does not match the current element")
            if operation == "set_text" and "expected" in edit:
                actual_text = "".join(element.itertext())
                if str(edit["expected"]) != actual_text:
                    raise ValueError(f"expected text precondition failed: expected={edit['expected']!r}, actual={actual_text!r}")
            if operation == "set_attribute" and "expected" in edit:
                attribute = str(edit.get("attribute") or "")
                actual_value = element.get(attribute)
                if actual_value != str(edit["expected"]):
                    raise ValueError(f"expected attribute precondition failed: expected={edit['expected']!r}, actual={actual_value!r}")
            if operation == "move" and "expected" in edit and element.get("transform", "") != str(edit["expected"]):
                raise ValueError("expected transform precondition does not match the current element")
            if operation == "set_text":
                value = edit.get("value", edit.get("text"))
                if value is None:
                    raise ValueError("set_text requires value")
                local_tag = element.tag.rsplit("}", 1)[-1]
                if local_tag == "text":
                    children = list(element)
                    tspans = [child for child in children if child.tag.rsplit("}", 1)[-1] == "tspan"]
                    if tspans:
                        tspans[0].text = str(value)
                        for child in tspans[1:]:
                            element.remove(child)
                        element.text = None
                    else:
                        element.text = str(value)
                elif local_tag == "tspan":
                    element.text = str(value)
                else:
                    raise ValueError("set_text target must be an SVG text or tspan element")
            elif operation == "set_attribute":
                attribute = str(edit.get("attribute") or "")
                if attribute not in SAFE_ATTRIBUTES or attribute.lower().startswith("on"):
                    raise ValueError(f"Attribute is not in the safe editable set: {attribute}")
                if "value" not in edit:
                    raise ValueError("set_attribute requires value")
                element.set(attribute, str(edit["value"]))
            elif operation == "move":
                dx, dy = float(edit.get("dx", 0)), float(edit.get("dy", 0))
                transform = element.get("transform", "").strip()
                element.set("transform", f"{transform} translate({dx:g} {dy:g})".strip())
            elif operation == "remove":
                parent = next((candidate for candidate in root.iter() if element in list(candidate)), None)
                if parent is None:
                    raise ValueError("Cannot remove the SVG root")
                parent.remove(element)
            else:
                raise ValueError(f"Unsupported edit operation: {operation}")
            after = ET.tostring(element, encoding="unicode") if operation != "remove" else "<removed/>"
            changes.append({**record, "status": "applied", "before": before, "after": after})
        except Exception as exc:
            failures.append({**record, "error": str(exc)})

    unrelated_changes = []
    for element_id, before_values in original_by_id.items():
        if element_id in targeted_ids:
            continue
        after_values = [ET.tostring(element, encoding="unicode") for element in root.iter() if element.get("id") == element_id]
        if before_values != after_values:
            unrelated_changes.append({"id": element_id, "before_count": len(before_values), "after_count": len(after_values)})

    tree.write(out / "figure.svg", encoding="utf-8", xml_declaration=True, short_empty_elements=True)
    output_hash = hashlib.sha256((out / "figure.svg").read_bytes()).hexdigest()
    report = {
        "mode": "source_preserving_edit", "source_file": str(source), "source_sha256": original_hash,
        "output_sha256": output_hash, "source_preserved_as": "source_original.svg",
        "requested": len(graph.get("edits") or []), "applied": len(changes), "failed": len(failures),
        "changes": changes, "failures": failures, "unrelated_changes": unrelated_changes,
        "namespaces_preserved": [{"prefix": prefix, "uri": uri} for prefix, uri in namespaces],
        "policy": "Comments/PIs and namespace prefixes are retained where ElementTree supports them; every unrelated ID-addressed element is compared before and after. Byte-identical formatting is not claimed; source_original.svg is the immutable original.",
    }
    (out / "edit_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    (out / "change_log.json").write_text(json.dumps(changes, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return report
