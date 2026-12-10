#!/usr/bin/env python3
"""Inspect an SVG using only the Python standard library."""

from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys
import xml.etree.ElementTree as ET


# A conservative allowlist: URLs, event handlers, and scripting attributes are
# deliberately excluded.  Values are serialized as inert JSON strings.
_SAFE_ATTRIBUTES = {
    "alignment-baseline",
    "baseline-shift",
    "clip-rule",
    "color",
    "color-interpolation",
    "color-rendering",
    "cx",
    "cy",
    "d",
    "direction",
    "display",
    "dominant-baseline",
    "fill",
    "fill-opacity",
    "fill-rule",
    "flood-color",
    "flood-opacity",
    "font",
    "font-family",
    "font-size",
    "font-size-adjust",
    "font-stretch",
    "font-style",
    "font-variant",
    "font-weight",
    "fr",
    "fx",
    "fy",
    "gradientTransform",
    "gradientUnits",
    "height",
    "image-rendering",
    "isolation",
    "letter-spacing",
    "lighting-color",
    "markerHeight",
    "markerUnits",
    "markerWidth",
    "mix-blend-mode",
    "offset",
    "opacity",
    "orient",
    "overflow",
    "paint-order",
    "pathLength",
    "patternContentUnits",
    "patternTransform",
    "patternUnits",
    "points",
    "preserveAspectRatio",
    "r",
    "refX",
    "refY",
    "rx",
    "ry",
    "shape-rendering",
    "spreadMethod",
    "stop-color",
    "stop-opacity",
    "stroke",
    "stroke-dasharray",
    "stroke-dashoffset",
    "stroke-linecap",
    "stroke-linejoin",
    "stroke-miterlimit",
    "stroke-opacity",
    "stroke-width",
    "style",
    "text-anchor",
    "text-decoration",
    "text-rendering",
    "transform",
    "unicode-bidi",
    "vector-effect",
    "viewBox",
    "visibility",
    "white-space",
    "width",
    "word-spacing",
    "writing-mode",
    "x",
    "x1",
    "x2",
    "y",
    "y1",
    "y2",
}


class _RejectingTreeBuilder(ET.TreeBuilder):
    """Tolerate comments/PIs while preventing DTD/entity processing."""

    def doctype(self, name: str, pubid: str | None, system: str | None) -> None:
        del name, pubid, system
        raise ValueError("DTD and entity declarations are not allowed in SVG")


def _local_name(tag: object) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1]


def _clean_id(element: ET.Element) -> str | None:
    identifier = element.get("id")
    if identifier is None or not identifier.strip():
        return None
    return identifier.strip()


def inspect_svg(source: str | Path) -> dict:
    """Return a deterministic, non-executing inventory of an SVG file."""

    source_path = Path(source)
    payload = source_path.read_bytes()
    parser = ET.XMLParser(target=_RejectingTreeBuilder())
    root = ET.fromstring(payload, parser=parser)
    if _local_name(root.tag) != "svg":
        raise ValueError(
            f"not an SVG document: root element is {_local_name(root.tag)!r}"
        )

    parent_map = {
        child: parent for parent in root.iter() for child in list(parent)
    }
    id_counts = Counter(
        identifier
        for element in root.iter()
        if (identifier := _clean_id(element)) is not None
    )

    elements: list[dict] = []
    for element in root.iter():
        identifier = _clean_id(element)
        if identifier is None:
            continue
        parent = parent_map.get(element)
        attributes = {
            name: value
            for name, value in element.attrib.items()
            if name in _SAFE_ATTRIBUTES
        }
        elements.append(
            {
                "id": identifier,
                "tag": _local_name(element.tag),
                "text_content": "".join(element.itertext()).strip(),
                "attributes": attributes,
                "parent_id": _clean_id(parent) if parent is not None else None,
                "duplicate": id_counts[identifier] > 1,
                "id_occurrences": id_counts[identifier],
            }
        )

    duplicate_ids = {
        identifier: count
        for identifier, count in sorted(id_counts.items())
        if count > 1
    }
    return {
        "source": str(source_path.resolve(strict=False)),
        "source_sha256": hashlib.sha256(payload).hexdigest(),
        "root": {
            "tag": "svg",
            "width": root.get("width"),
            "height": root.get("height"),
            "viewBox": root.get("viewBox"),
        },
        "element_count": len(elements),
        "unique_id_count": len(id_counts),
        "duplicate_ids": duplicate_ids,
        "elements": elements,
    }


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write("\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Inventory IDs, geometry, and safe styles in an SVG file."
    )
    parser.add_argument("source", type=Path, help="source SVG file")
    parser.add_argument("--out", required=True, type=Path, help="output JSON file")
    args = parser.parse_args(argv)

    try:
        result = inspect_svg(args.source)
        _write_json(args.out, result)
    except Exception as exc:
        print(f"inspect_svg.py: error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
