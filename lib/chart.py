"""Editable line/scatter/bar charts bound to actual CSV/TSV/JSON source data.

The agent declares files and columns; this module never invents observations or
infers scientific values from prose. Every rendered point retains its source row,
raw text, parsed value, and evidence reference in data_mapping.json.
"""
from __future__ import annotations

import copy
import csv
import hashlib
import io
import json
import math
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from .svg import SVGBuilder, _rect
from .text import TextMetrics

PALETTE = ("#2563eb", "#dc2626", "#059669", "#7c3aed", "#d97706", "#0891b2", "#be185d")


def _write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8", newline="\n")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _field(row: dict[str, Any], column: str) -> Any:
    if column in row:
        return row[column]
    value: Any = row
    for part in column.split("."):
        if not isinstance(value, dict) or part not in value:
            raise ValueError(f"Column/field '{column}' is absent")
        value = value[part]
    return value


def _number(value: Any, context: str) -> float:
    if value is None or isinstance(value, bool) or not str(value).strip():
        raise ValueError(f"{context}: a finite numeric value is required, got {value!r}")
    try:
        result = float(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{context}: non-numeric value {value!r}") from exc
    if not math.isfinite(result):
        raise ValueError(f"{context}: non-finite value {value!r}")
    return result


def _read_table(path: Path) -> tuple[list[str], list[dict[str, Any]]]:
    suffix = path.suffix.lower()
    if suffix in (".csv", ".tsv", ".txt"):
        text = path.read_text(encoding="utf-8-sig")
        delimiter = "\t" if suffix == ".tsv" else ","
        if suffix == ".txt":
            try:
                delimiter = csv.Sniffer().sniff(text[:4096], delimiters=",\t").delimiter
            except csv.Error:
                delimiter = ","
        reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
        fields = [str(item) for item in (reader.fieldnames or []) if item is not None]
        if not fields:
            raise ValueError(f"{path.name}: no header row was found")
        rows = [dict(row) for row in reader]
    elif suffix == ".json":
        value = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(value, dict):
            candidate = next((value[key] for key in ("records", "rows", "data")
                              if isinstance(value.get(key), list)), None)
            if candidate is not None:
                value = candidate
            elif value and all(isinstance(column, list) for column in value.values()):
                lengths = {len(column) for column in value.values()}
                if len(lengths) != 1:
                    raise ValueError(f"{path.name}: JSON columns have unequal lengths")
                count = lengths.pop()
                value = [{key: column[index] for key, column in value.items()} for index in range(count)]
        if not isinstance(value, list) or any(not isinstance(row, dict) for row in value):
            raise ValueError(f"{path.name}: JSON data must be records or equal-length columns")
        rows = [dict(row) for row in value]
        fields = list(dict.fromkeys(str(key) for row in rows for key in row))
    else:
        raise ValueError(f"{path.name}: supported source data are CSV, TSV, TXT, or JSON")
    if not rows:
        raise ValueError(f"{path.name}: source table contains no data rows")
    return fields, rows


def _column(spec: Any, kind: str) -> tuple[str, str | None]:
    if isinstance(spec, str):
        return spec, None
    if isinstance(spec, dict):
        column = spec.get("column") or spec.get("field") or spec.get("key")
        if column:
            label = spec.get("label")
            unit = spec.get("unit")
            if label and unit and "(" not in str(label):
                label = f"{label} ({unit})"
            return str(column), str(label) if label else None
    raise ValueError(f"Chart {kind} must declare a source column")


def _normalize_chart(raw: dict[str, Any], index: int, base_dir: Path) -> dict[str, Any]:
    chart = copy.deepcopy(raw)
    chart_id = str(chart.get("id") or f"chart_{index + 1}")
    chart_type = str(chart.get("type") or chart.get("kind") or "line").lower()
    if chart_type not in ("line", "scatter", "bar"):
        raise ValueError(f"{chart_id}: unsupported chart type '{chart_type}'")
    locator = chart.get("data_file") or chart.get("data_source") or chart.get("file")
    if not locator:
        raise ValueError(f"{chart_id}: data_file is required; inline or invented data are not accepted")
    path = Path(str(locator))
    if not path.is_absolute():
        path = base_dir / path
    path = path.resolve()
    if not path.is_file():
        raise ValueError(f"{chart_id}: source data file not found: {locator}")
    fields, rows = _read_table(path)
    x_spec = chart.get("x") or chart.get("x_column")
    x_column, x_spec_label = _column(x_spec, "x")
    raw_series = chart.get("series") or chart.get("y") or chart.get("y_columns")
    if isinstance(raw_series, (str, dict)):
        raw_series = [raw_series]
    if not isinstance(raw_series, list) or not raw_series:
        raise ValueError(f"{chart_id}: at least one y series is required")
    chart_evidence = chart.get("evidence_id")

    raw_x = [_field(row, x_column) for row in rows]
    if any(value is None or not str(value).strip() for value in raw_x):
        raise ValueError(f"{chart_id}.{x_column}: every source row needs a non-empty x value")
    numeric_x = chart_type != "bar"
    parsed_x: list[Any] = []
    if numeric_x:
        try:
            parsed_x = [_number(value, f"{chart_id}.{x_column} row {row_index + 1}")
                        for row_index, value in enumerate(raw_x)]
        except ValueError:
            numeric_x = False
            parsed_x = []
    if not numeric_x:
        parsed_x = [str(value) for value in raw_x]
        categories = list(dict.fromkeys(parsed_x))
        category_position = {value: position for position, value in enumerate(categories)}

    series = []
    for series_index, raw in enumerate(raw_series):
        item = dict(raw) if isinstance(raw, dict) else {"column": str(raw)}
        y_column, y_spec_label = _column(item, f"series[{series_index}]")
        label = str(item.get("label") or y_spec_label or y_column)
        evidence_id = item.get("evidence_id") or chart_evidence
        points = []
        for row_index, row in enumerate(rows):
            raw_y = _field(row, y_column)
            y = _number(raw_y, f"{chart_id}.{y_column} row {row_index + 1}")
            x_value = parsed_x[row_index]
            plot_x = (float(x_value) if numeric_x else float(category_position[x_value]))
            points.append({"source_row": row_index + 1, "x_raw": str(raw_x[row_index]),
                           "y_raw": str(raw_y), "x": x_value, "y": y, "plot_x": plot_x})
        if chart_type == "line" and numeric_x and chart.get("sort_x", True):
            points.sort(key=lambda point: (point["plot_x"], point["source_row"]))
        series.append({"id": str(item.get("id") or f"series_{series_index + 1}"),
                       "column": y_column, "label": label, "evidence_id": evidence_id,
                       "color": str(item.get("color") or PALETTE[series_index % len(PALETTE)]),
                       "points": points})
    x_label = str(chart.get("x_label") or x_spec_label or x_column)
    y_label = str(chart.get("y_label") or (series[0]["label"] if len(series) == 1 else "Value"))
    return {"id": chart_id, "type": chart_type, "title": str(chart.get("title") or chart_id),
            "data_file": str(locator), "resolved_data_file": str(path), "source_sha256": _sha256(path),
            "source_fields": fields, "rows_read": len(rows),
            "x": {"column": x_column, "label": x_label, "kind": "numeric" if numeric_x else "categorical",
                  "categories": list(dict.fromkeys(parsed_x)) if not numeric_x else None},
            "series": series, "x_label": x_label, "y_label": y_label, "evidence_id": chart_evidence,
            "sort_x": bool(chart.get("sort_x", chart_type == "line" and numeric_x))}


def _ticks(low: float, high: float, count: int = 5) -> list[float]:
    if not (math.isfinite(low) and math.isfinite(high)):
        return []
    if high <= low:
        return [low]
    rough = (high - low) / max(2, count)
    magnitude = 10 ** math.floor(math.log10(rough))
    step = next((multiplier * magnitude for multiplier in (1, 2, 2.5, 5, 10)
                 if rough <= multiplier * magnitude), 10 * magnitude)
    start = math.ceil(low / step - 1e-10) * step
    values = []
    value = start
    while value <= high + step * 1e-8 and len(values) < 20:
        values.append(0.0 if abs(value) < step * 1e-10 else value)
        value += step
    return values if len(values) >= 2 else [low, high]


def _tick(value: float) -> str:
    return f"{value:.7g}"


def _legend_layout(metrics: TextMetrics, chart: dict[str, Any], x: float, width: float) -> tuple[list[list[dict[str, Any]]], int]:
    rows: list[list[dict[str, Any]]] = [[]]
    cursor = x
    for item in chart["series"]:
        entry_width = 34 + metrics.width(item["label"], 11) + 16
        if rows[-1] and cursor + entry_width > x + width:
            rows.append([])
            cursor = x
        entry = {"series": item, "x": cursor, "row": len(rows) - 1}
        rows[-1].append(entry)
        cursor += entry_width
    return rows, len(rows)


def render_charts(graph: dict[str, Any], out_dir: str | Path, font: dict[str, Any], style: dict[str, Any]) -> dict[str, Any]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    normalized = copy.deepcopy(graph)
    raw_charts = normalized.get("charts")
    if isinstance(raw_charts, dict):
        raw_charts = [raw_charts]
    if not isinstance(raw_charts, list) or not raw_charts:
        raise ValueError("graph.charts must contain at least one chart")
    base_dir = Path(normalized.get("_base_dir") or out)
    charts = [_normalize_chart(raw, index, base_dir) for index, raw in enumerate(raw_charts)
              if isinstance(raw, dict)]
    if len(charts) != len(raw_charts):
        raise ValueError("Every chart must be an object")
    metrics = TextMetrics(font)
    builder = SVGBuilder(metrics)
    background = str((normalized.get("canvas") or {}).get("background") or style.get("background") or "#ffffff")
    width = max(900.0, float((normalized.get("canvas") or {}).get("width") or 1100))
    cursor = 64.0
    layouts = []
    for chart in charts:
        plot_x = 108.0
        plot_width = width - 216.0
        legend_rows, legend_count = _legend_layout(metrics, chart, plot_x, plot_width)
        plot_y = cursor + 90 + legend_count * 22
        plot_height = 260.0
        panel_height = (plot_y - cursor) + plot_height + 112
        layouts.append({"chart": chart, "y": cursor, "height": panel_height, "plot_x": plot_x,
                        "plot_y": plot_y, "plot_width": plot_width, "plot_height": plot_height,
                        "legend_rows": legend_rows})
        cursor += panel_height
    height = cursor + 18
    builder.rect("layer-background", "canvas-background", _rect(0, 0, width, height), background)
    title = str(normalized.get("title") or "Source-data chart")
    builder.text("layer-labels", "figure-title", 40, 22, [title], 22, "#0f172a", weight=650,
                 object_type="figure_title", object_id="figure")

    for layout in layouts:
        chart = layout["chart"]
        chart_id = chart["id"]
        top = layout["y"]
        panel = _rect(32, top, width - 64, layout["height"] - 12)
        builder.rect("layer-background", f"panel-{chart_id}", panel, "#ffffff", "#cbd5e1", 1, 8,
                     "chart_panel", chart_id, chart.get("evidence_id"))
        builder.text("layer-labels", f"title-{chart_id}", 48, top + 12, [chart["title"]], 18,
                     "#0f172a", weight=600, object_type="chart_title", object_id=chart_id,
                     evidence_id=chart.get("evidence_id"))
        px, py = layout["plot_x"], layout["plot_y"]
        pw, ph = layout["plot_width"], layout["plot_height"]
        builder.text("layer-labels", f"y-title-{chart_id}", px, top + 43, [chart["y_label"]], 12,
                     "#334155", weight=600, object_type="axis_title", object_id=f"{chart_id}.y")
        for row in layout["legend_rows"]:
            for entry in row:
                series = entry["series"]
                ly = top + 65 + entry["row"] * 22
                builder.line("layer-legend", f"legend-{chart_id}-{series['id']}",
                             [entry["x"], ly + 7], [entry["x"] + 24, ly + 7], series["color"], 2.4,
                             "legend_series", f"{chart_id}.{series['id']}", series.get("evidence_id"))
                builder.text("layer-legend", f"legend-label-{chart_id}-{series['id']}", entry["x"] + 32, ly,
                             [series["label"]], 11, "#334155", object_type="legend_label",
                             object_id=f"{chart_id}.{series['id']}", evidence_id=series.get("evidence_id"))

        all_points = [point for series in chart["series"] for point in series["points"]]
        y_values = [point["y"] for point in all_points]
        y_min, y_max = min(y_values), max(y_values)
        if chart["type"] == "bar":
            y_min, y_max = min(0.0, y_min), max(0.0, y_max)
        if y_max == y_min:
            delta = abs(y_max) * 0.1 or 1.0
            y_min, y_max = y_min - delta, y_max + delta
        elif chart["type"] != "bar":
            padding = (y_max - y_min) * 0.08
            y_min, y_max = y_min - padding, y_max + padding
        y_ticks = _ticks(y_min, y_max)
        def sy(value: float) -> float:
            return py + ph - (value - y_min) / (y_max - y_min) * ph
        for tick_value in y_ticks:
            yy = sy(tick_value)
            builder.line("layer-background", f"grid-{chart_id}-{tick_value}", [px, yy], [px + pw, yy],
                         "#e2e8f0", 0.8, "grid", chart_id)
            builder.text("layer-labels", f"y-tick-{chart_id}-{tick_value}", px - 10, yy - 7,
                         [_tick(tick_value)], 10.5, "#475569", "end", object_type="axis_tick",
                         object_id=f"{chart_id}.y")
        builder.line("layer-parts", f"axis-y-{chart_id}", [px, py], [px, py + ph], "#334155", 1.2,
                     "axis", f"{chart_id}.y")
        builder.line("layer-parts", f"axis-x-{chart_id}", [px, py + ph], [px + pw, py + ph], "#334155", 1.2,
                     "axis", f"{chart_id}.x")

        numeric_x = chart["x"]["kind"] == "numeric"
        if numeric_x:
            x_values = [point["plot_x"] for point in all_points]
            x_min, x_max = min(x_values), max(x_values)
            if x_max == x_min:
                delta = abs(x_max) * 0.05 or 0.5
                x_min, x_max = x_min - delta, x_max + delta
            def sx(value: float) -> float:
                return px + (value - x_min) / (x_max - x_min) * pw
            for tick_value in _ticks(x_min, x_max):
                xx = sx(tick_value)
                builder.line("layer-parts", f"x-tick-line-{chart_id}-{tick_value}", [xx, py + ph], [xx, py + ph + 5],
                             "#334155", 1, "axis_tick_mark", chart_id)
                builder.text("layer-labels", f"x-tick-{chart_id}-{tick_value}", xx, py + ph + 10,
                             [_tick(tick_value)], 10.5, "#475569", "middle", object_type="axis_tick",
                             object_id=f"{chart_id}.x")
        else:
            categories = chart["x"]["categories"]
            count = len(categories)
            def sx(value: float) -> float:
                return px + (value + 0.5) / count * pw
            tick_indices = list(range(count)) if count <= 8 else sorted({round(i * (count - 1) / 7) for i in range(8)})
            for category_index in tick_indices:
                xx = sx(float(category_index))
                lines = metrics.wrap(categories[category_index], max(50, pw / max(1, len(tick_indices)) - 8), 10.5, 2)
                builder.text("layer-labels", f"x-tick-{chart_id}-{category_index}", xx, py + ph + 10,
                             lines, 10.5, "#475569", "middle", object_type="axis_tick", object_id=f"{chart_id}.x")
        builder.text("layer-labels", f"x-title-{chart_id}", px + pw / 2, py + ph + 57,
                     [chart["x_label"]], 12, "#334155", "middle", 600, "axis_title", f"{chart_id}.x")

        category_count = len(chart["x"]["categories"] or []) if not numeric_x else 0
        for series in chart["series"]:
            points = series["points"]
            coords = [[sx(point["plot_x"]), sy(point["y"])] for point in points]
            object_prefix = f"{chart_id}.{series['id']}"
            if chart["type"] == "bar":
                group_width = pw / max(1, category_count)
                bar_width = group_width * 0.76 / len(chart["series"])
                series_index = chart["series"].index(series)
                for point, coord in zip(points, coords):
                    center = coord[0] + (series_index - (len(chart["series"]) - 1) / 2) * bar_width
                    zero_y = sy(0.0)
                    bar_top = min(coord[1], zero_y)
                    bar_height = max(0.5, abs(zero_y - coord[1]))
                    builder.rect("layer-parts", f"bar-{object_prefix}-{point['source_row']}",
                                 _rect(center - bar_width / 2, bar_top, bar_width, bar_height),
                                 series["color"], series["color"], 0.6, 1, "data_point",
                                 f"{object_prefix}.row{point['source_row']}", series.get("evidence_id"))
            else:
                if chart["type"] == "line" and len(coords) > 1:
                    builder.path("layer-pipes", f"line-{object_prefix}", coords, series["color"], 2.2,
                                 object_type="chart_series", object_id=object_prefix,
                                 evidence_id=series.get("evidence_id"))
                for point, coord in zip(points, coords):
                    builder.circle("layer-parts", f"point-{object_prefix}-{point['source_row']}",
                                   coord[0], coord[1], 3.2, "#ffffff", series["color"], "data_point",
                                   f"{object_prefix}.row{point['source_row']}", series.get("evidence_id"))
        source_note = f"Source: {chart['data_file']} | rows: {chart['rows_read']} | SHA-256: {chart['source_sha256'][:12]}…"
        builder.text("layer-labels", f"source-{chart_id}", 48, py + ph + 86, [source_note], 9.5,
                     "#64748b", object_type="source_note", object_id=chart_id,
                     evidence_id=chart.get("evidence_id"))

    svg = builder.render(width, height, background)
    (out / "figure.svg").write_text(svg, encoding="utf-8", newline="\n")
    _write_json(out / "element_map.json", builder.element_map)
    mapping = {"policy": "Actual external source rows; no fitted, interpolated, or agent-invented observations.",
               "charts": charts}
    _write_json(out / "data_mapping.json", mapping)
    overflow = []
    for element_id, box in builder.bounds.items():
        if box["x"] < -0.5 or box["y"] < -0.5 or box["x"] + box["width"] > width + 0.5 or box["y"] + box["height"] > height + 0.5:
            overflow.append({"element_id": element_id, "bounds": box})
    normalized["charts"] = charts
    normalized["render_record"] = {"mode": "charts", "canvas": {"width": width, "height": height},
                                   "overflow": overflow, "warnings": [],
                                   "charts": [{"id": chart["id"], "type": chart["type"],
                                               "rows": chart["rows_read"], "series": len(chart["series"]),
                                               "source_sha256": chart["source_sha256"]} for chart in charts]}
    _write_json(out / "render_record.json", normalized["render_record"])
    return normalized


def verify_charts(graph: dict[str, Any], export: dict[str, Any], evidence: dict[str, Any], out_dir: str | Path) -> list[dict[str, Any]]:
    from .verify import _check, _reference_problems, _with_export_checks

    charts = graph.get("charts") or []
    checks = [_check("scientific chart content present", "pass" if charts else "fail", f"charts={len(charts)}")]
    source_errors = []
    mapping_errors = []
    references = []
    for chart in charts:
        chart_id = str(chart.get("id"))
        references.append((f"chart:{chart_id}", str(chart.get("evidence_id") or "")))
        path = Path(str(chart.get("resolved_data_file") or ""))
        try:
            if not path.is_file() or _sha256(path) != chart.get("source_sha256"):
                source_errors.append(f"{chart_id}: source file/hash mismatch")
        except OSError as exc:
            source_errors.append(f"{chart_id}: {exc}")
        rows = int(chart.get("rows_read") or 0)
        if rows <= 0 or not chart.get("x_label") or not chart.get("y_label"):
            mapping_errors.append(f"{chart_id}: empty data or missing axis label")
        for series in chart.get("series") or []:
            references.append((f"series:{chart_id}.{series.get('id')}", str(series.get("evidence_id") or "")))
            points = series.get("points") or []
            if len(points) != rows:
                mapping_errors.append(f"{chart_id}.{series.get('id')}: mapped {len(points)}/{rows} rows")
            for point in points:
                if not all(math.isfinite(float(point[key])) for key in ("y", "plot_x")):
                    mapping_errors.append(f"{chart_id}.{series.get('id')}: non-finite point")
    checks.append(_check("actual source data hashes verified", "pass" if charts and not source_errors else "fail",
                         "Every chart source file matches its rendered SHA-256." if not source_errors else "; ".join(source_errors)))
    checks.append(_check("all source rows mapped to finite values", "pass" if charts and not mapping_errors else "fail",
                         "No selected source row was dropped and every plotted value is finite." if not mapping_errors else "; ".join(mapping_errors)))
    missing = [label for label, reference in references if not reference]
    problems = _reference_problems([(label, reference) for label, reference in references if reference], evidence)
    checks.append(_check("chart elements have verified evidence", "pass" if charts and not missing and not problems and evidence.get("failed", 1) == 0 else "fail",
                         f"missing={missing}; unknown_or_unverified={problems}"))
    checks.append(_check("evidence quotes verified verbatim", "pass" if evidence.get("total", 0) > 0 and evidence.get("failed", 1) == 0 else "fail",
                         f"passed={evidence.get('passed', 0)}/{evidence.get('total', 0)}; policy=exact locator match"))
    overflow = (graph.get("render_record") or {}).get("overflow") or []
    checks.append(_check("canvas and label overflow", "pass" if not overflow else "fail",
                         "No renderer-detected overflow." if not overflow else json.dumps(overflow, ensure_ascii=False)))
    checks.append(_check("data mapping retained", "pass" if (Path(out_dir) / "data_mapping.json").is_file() else "fail",
                         "data_mapping.json retains source rows, raw values, parsed values, and series columns."))
    try:
        root = ET.parse(Path(out_dir) / "figure.svg").getroot()
        layers = {element.get("id") for element in root.iter() if element.tag.rsplit("}", 1)[-1] == "g"}
        required = {"layer-background", "layer-pipes", "layer-parts", "layer-steps", "layer-route", "layer-labels", "layer-legend"}
        ids = [element.get("id") for element in root.iter() if element.get("id")]
        editable = required <= layers and len(ids) == len(set(ids)) and any(element.tag.rsplit("}", 1)[-1] == "text" for element in root.iter())
    except Exception:
        editable = False
    checks.append(_check("layered editable chart SVG", "pass" if editable else "fail",
                         "Required layers, unique element IDs, and editable text are present."))
    _with_export_checks(checks, export)
    return checks
