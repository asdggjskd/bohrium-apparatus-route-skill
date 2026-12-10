"""Layered, source-bound apparatus and technical-route SVG renderer.

The public entry point is ``render_figure(graph, out_dir, font, style)``.  Only
Python's standard library and, optionally, Pillow (through lib.text) are used.
No scientific entities or evidence identifiers are inferred from prose.
"""
from __future__ import annotations

import copy
import hashlib
import heapq
import html
import json
import math
import re
from pathlib import Path
from typing import Any, Iterable, Sequence

try:
    from .text import TextMetrics
except ImportError:  # Also permit loading this file with lib/ directly on sys.path.
    from text import TextMetrics  # type: ignore


ROLE_STYLES: dict[str, dict[str, Any]] = {
    "process": {"color": "#334155", "dash": None, "label": "Process"},
    "feed": {"color": "#2563eb", "dash": None, "label": "Feed"},
    "recycle": {"color": "#0f766e", "dash": "10 6", "label": "Recycle"},
    "waste": {"color": "#c2410c", "dash": "3 5", "label": "Waste"},
    "energy": {"color": "#a16207", "dash": "12 4", "label": "Energy"},
    "information": {"color": "#7e22ce", "dash": "2 5", "label": "Information"},
}
CHANNEL_DASH: dict[str, str | None] = {
    "bulk": None, "liquid": None, "material": None, "sequence": None,
    "gas": "7 4", "pressure": "5 3", "signal": "10 3 2 3", "data": "2 4",
    "power": "12 3 2 3", "beam": "2 3", "mechanical": "12 3", "temporal": "8 4",
}
def _part_symbol(part: dict[str, Any]) -> str:
    """Select an editable pictogram from an explicit symbol or declared kind."""
    explicit = str(part.get("symbol") or "").strip().lower()
    allowed = {"unit", "pump", "valve", "vessel", "sensor", "controller", "sample",
               "waste", "filter", "decision", "junction"}
    if explicit in allowed:
        return explicit
    kind = str(part.get("kind") or "unit").strip().lower()
    aliases = [
        ("pump", ("pump", "compressor", "blower", "泵", "压缩机", "风机")),
        ("valve", ("valve", "阀")),
        ("filter", ("filter", "membrane", "separator", "过滤", "膜", "分离")),
        ("sensor", ("sensor", "detector", "meter", "gauge", "transmitter", "传感", "检测", "仪表")),
        ("controller", ("computer", "controller", "acquisition", "data logger", "plc", "计算", "控制", "采集")),
        ("waste", ("waste", "sink", "drain", "effluent", "废", "排放")),
        ("sample", ("sample", "feed", "source", "inlet", "样品", "进样", "原料")),
        ("decision", ("decision", "branch", "判断", "决策", "分支")),
        ("junction", ("junction", "splitter", "merger", "manifold", "分流", "合流", "接头")),
        ("vessel", ("vessel", "tank", "reservoir", "collector", "collection", "column", "reactor", "fermenter", "容器", "罐", "收集", "反应器", "柱")),
    ]
    return next((symbol for symbol, tokens in aliases if any(token in kind for token in tokens)), "unit")


SIDES = {"left", "right", "top", "bottom"}
SIDE_VECTORS = {"left": (-1, 0), "right": (1, 0), "top": (0, -1), "bottom": (0, 1)}


def _finite(value: Any, default: float) -> float:
    try:
        number = float(value)
        return number if math.isfinite(number) else default
    except (TypeError, ValueError):
        return default


def _positive(value: Any, default: float, minimum: float = 1.0) -> float:
    return max(minimum, _finite(value, default))


def _fmt(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        number = float(value)
        if abs(number) < 0.0000005:
            number = 0.0
        return f"{number:.3f}".rstrip("0").rstrip(".")
    return str(value)


def _point(x: float, y: float) -> list[float]:
    return [round(float(x), 3), round(float(y), 3)]


def _safe_id(value: Any) -> str:
    text = re.sub(r"[^A-Za-z0-9_.-]+", "-", str(value or "item")).strip("-.")
    return text or "item"


def _rect(x: float, y: float, width: float, height: float) -> dict[str, float]:
    return {"x": float(x), "y": float(y), "width": float(width), "height": float(height)}


def _right(box: dict[str, float]) -> float:
    return box["x"] + box["width"]


def _bottom(box: dict[str, float]) -> float:
    return box["y"] + box["height"]


def _overlap(a: dict[str, float], b: dict[str, float], gap: float = 0.0) -> bool:
    return not (_right(a) + gap <= b["x"] or _right(b) + gap <= a["x"] or
                _bottom(a) + gap <= b["y"] or _bottom(b) + gap <= a["y"])


def _union(boxes: Iterable[dict[str, float]]) -> dict[str, float] | None:
    values = [box for box in boxes if box]
    if not values:
        return None
    x0 = min(box["x"] for box in values)
    y0 = min(box["y"] for box in values)
    x1 = max(_right(box) for box in values)
    y1 = max(_bottom(box) for box in values)
    return _rect(x0, y0, x1 - x0, y1 - y0)


def _write_text(path: Path, text: str) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _write_json(path: Path, value: Any) -> None:
    _write_text(path, json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def _evidence(value: Any) -> Any:
    """Keep evidence source-bound and JSON-simple; never manufacture a reference."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def orthogonal_conflict(a: Sequence[float], b: Sequence[float], c: Sequence[float], d: Sequence[float],
                        allowed_points: Sequence[Sequence[float]] = ()) -> dict[str, Any] | None:
    """Return a crossing/touch/overlap record for two orthogonal segments.

    A point is excused only when it is an explicitly allowed shared interface.
    Positive-length collinear overlap is always a conflict.
    """
    eps = 1e-6
    ax, ay, bx, by = map(float, (a[0], a[1], b[0], b[1]))
    cx, cy, dx, dy = map(float, (c[0], c[1], d[0], d[1]))
    a_horizontal = abs(ay - by) <= eps
    b_horizontal = abs(cy - dy) <= eps
    a_vertical = abs(ax - bx) <= eps
    b_vertical = abs(cx - dx) <= eps
    if not ((a_horizontal or a_vertical) and (b_horizontal or b_vertical)):
        return {"type": "non_orthogonal", "point": None}

    def allowed(x: float, y: float) -> bool:
        return any(abs(x - float(p[0])) <= eps and abs(y - float(p[1])) <= eps for p in allowed_points)

    def within(value: float, end1: float, end2: float) -> bool:
        return min(end1, end2) - eps <= value <= max(end1, end2) + eps

    if a_horizontal != b_horizontal:
        h1, h2, h = (ax, bx, ay) if a_horizontal else (cx, dx, cy)
        if a_horizontal:
            vertical_x, vertical_y1, vertical_y2 = cx, cy, dy
        else:
            vertical_x, vertical_y1, vertical_y2 = ax, ay, by
        if within(vertical_x, h1, h2) and within(h, vertical_y1, vertical_y2):
            if allowed(vertical_x, h):
                return None
            return {"type": "crossing", "point": _point(vertical_x, h)}
        return None
    if a_horizontal and b_horizontal:
        if abs(ay - cy) > eps:
            return None
        lo, hi = max(min(ax, bx), min(cx, dx)), min(max(ax, bx), max(cx, dx))
        if hi - lo > eps:
            return {"type": "collinear_overlap", "points": [_point(lo, ay), _point(hi, ay)]}
        if hi - lo >= -eps and not allowed(hi, ay):
            return {"type": "endpoint_touch", "point": _point(hi, ay)}
        return None
    if abs(ax - cx) > eps:
        return None
    lo, hi = max(min(ay, by), min(cy, dy)), min(max(ay, by), max(cy, dy))
    if hi - lo > eps:
        return {"type": "collinear_overlap", "points": [_point(ax, lo), _point(ax, hi)]}
    if hi - lo >= -eps and not allowed(ax, hi):
        return {"type": "endpoint_touch", "point": _point(ax, hi)}
    return None


class SVGBuilder:
    """Small XML writer which assigns ids and evidence attributes uniformly."""

    def __init__(self, metrics: TextMetrics) -> None:
        self.metrics = metrics
        self.layer_names = (
            "layer-background", "layer-pipes", "layer-parts", "layer-steps",
            "layer-route", "layer-labels", "layer-legend",
        )
        self.layers: dict[str, list[str]] = {name: [] for name in self.layer_names}
        self.used_ids: set[str] = set(self.layer_names)
        self.element_map: dict[str, dict[str, Any]] = {}
        self.bounds: dict[str, dict[str, float]] = {}
        self.defs: list[str] = []
        self._marker_ids: set[str] = set()

    def _id(self, preferred: Any) -> str:
        base = _safe_id(preferred)
        candidate = base
        suffix = 2
        while candidate in self.used_ids:
            candidate = f"{base}-{suffix}"
            suffix += 1
        self.used_ids.add(candidate)
        return candidate

    def marker(self, name: str, color: str) -> str:
        marker_id = f"marker-{_safe_id(name)}"
        if marker_id in self._marker_ids:
            return marker_id
        self._marker_ids.add(marker_id)
        marker_id = self._id(marker_id)
        self.defs.append(
            f'<marker id="{marker_id}" viewBox="0 0 10 10" refX="9" refY="5" '
            'markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
            f'<path d="M 0 0 L 10 5 L 0 10 z" fill="{html.escape(color, quote=True)}"/>'
            '</marker>'
        )
        return marker_id

    def add(self, layer: str, tag: str, preferred_id: Any,
            attrs: dict[str, Any] | None = None, content: str | None = None,
            object_type: str = "decoration", object_id: Any = None,
            evidence_id: Any = None, bbox: dict[str, float] | None = None) -> str:
        element_id = self._id(preferred_id)
        values: dict[str, Any] = {
            "id": element_id,
            "data-object-type": object_type,
            "data-object-id": "" if object_id is None else str(object_id),
            "data-evidence-id": "" if evidence_id is None else str(evidence_id),
        }
        values.update(attrs or {})
        rendered = " ".join(
            f'{key}="{html.escape(_fmt(value), quote=True)}"'
            for key, value in values.items() if value is not None
        )
        if content is None:
            self.layers[layer].append(f"<{tag} {rendered}/>")
        else:
            self.layers[layer].append(f"<{tag} {rendered}>{content}</{tag}>")
        self.element_map[element_id] = {
            "object_type": object_type,
            "object_id": object_id,
            "evidence_id": _evidence(evidence_id),
        }
        if bbox is not None:
            self.bounds[element_id] = bbox
        return element_id

    def rect(self, layer: str, preferred_id: Any, box: dict[str, float],
             fill: str = "none", stroke: str = "none", stroke_width: float = 1,
             radius: float = 0, object_type: str = "decoration", object_id: Any = None,
             evidence_id: Any = None, extra: dict[str, Any] | None = None) -> str:
        attrs: dict[str, Any] = {
            "x": box["x"], "y": box["y"], "width": box["width"], "height": box["height"],
            "rx": radius, "fill": fill, "stroke": stroke, "stroke-width": stroke_width,
        }
        attrs.update(extra or {})
        return self.add(layer, "rect", preferred_id, attrs, object_type=object_type,
                        object_id=object_id, evidence_id=evidence_id, bbox=box)

    def line(self, layer: str, preferred_id: Any, a: Sequence[float], b: Sequence[float],
             stroke: str, stroke_width: float = 1, object_type: str = "decoration",
             object_id: Any = None, evidence_id: Any = None,
             extra: dict[str, Any] | None = None) -> str:
        attrs: dict[str, Any] = {
            "x1": a[0], "y1": a[1], "x2": b[0], "y2": b[1],
            "stroke": stroke, "stroke-width": stroke_width,
        }
        attrs.update(extra or {})
        box = _rect(min(a[0], b[0]) - stroke_width, min(a[1], b[1]) - stroke_width,
                    abs(a[0] - b[0]) + 2 * stroke_width,
                    abs(a[1] - b[1]) + 2 * stroke_width)
        return self.add(layer, "line", preferred_id, attrs, object_type=object_type,
                        object_id=object_id, evidence_id=evidence_id, bbox=box)

    def circle(self, layer: str, preferred_id: Any, cx: float, cy: float, radius: float,
               fill: str, stroke: str, object_type: str, object_id: Any,
               evidence_id: Any) -> str:
        return self.add(layer, "circle", preferred_id,
                        {"cx": cx, "cy": cy, "r": radius, "fill": fill,
                         "stroke": stroke, "stroke-width": 1.5},
                        object_type=object_type, object_id=object_id, evidence_id=evidence_id,
                        bbox=_rect(cx - radius - 1, cy - radius - 1,
                                   2 * (radius + 1), 2 * (radius + 1)))

    def polygon(self, layer: str, preferred_id: Any, points: Sequence[Sequence[float]],
                fill: str, stroke: str, stroke_width: float = 1.5,
                object_type: str = "symbol", object_id: Any = None,
                evidence_id: Any = None, extra: dict[str, Any] | None = None) -> str:
        attrs: dict[str, Any] = {
            "points": " ".join(f"{_fmt(p[0])},{_fmt(p[1])}" for p in points),
            "fill": fill, "stroke": stroke, "stroke-width": stroke_width,
            "stroke-linejoin": "round",
        }
        attrs.update(extra or {})
        xs = [float(p[0]) for p in points]
        ys = [float(p[1]) for p in points]
        box = _rect(min(xs) - stroke_width, min(ys) - stroke_width,
                    max(xs) - min(xs) + 2 * stroke_width, max(ys) - min(ys) + 2 * stroke_width)
        return self.add(layer, "polygon", preferred_id, attrs, object_type=object_type,
                        object_id=object_id, evidence_id=evidence_id, bbox=box)

    def path(self, layer: str, preferred_id: Any, points: Sequence[Sequence[float]],
             stroke: str, stroke_width: float = 2, dash: str | None = None,
             marker_start: str | None = None, marker_end: str | None = None,
             object_type: str = "pipe", object_id: Any = None, evidence_id: Any = None,
             extra: dict[str, Any] | None = None) -> str:
        data = " ".join(("M" if index == 0 else "L") + f" {_fmt(p[0])} {_fmt(p[1])}"
                        for index, p in enumerate(points))
        attrs: dict[str, Any] = {
            "d": data, "fill": "none", "stroke": stroke, "stroke-width": stroke_width,
            "stroke-linecap": "round", "stroke-linejoin": "round",
            "stroke-dasharray": dash,
            "marker-start": f"url(#{marker_start})" if marker_start else None,
            "marker-end": f"url(#{marker_end})" if marker_end else None,
        }
        attrs.update(extra or {})
        box = None
        if points:
            pad = stroke_width + 3
            xs = [float(p[0]) for p in points]
            ys = [float(p[1]) for p in points]
            box = _rect(min(xs) - pad, min(ys) - pad, max(xs) - min(xs) + 2 * pad,
                        max(ys) - min(ys) + 2 * pad)
        return self.add(layer, "path", preferred_id, attrs, object_type=object_type,
                        object_id=object_id, evidence_id=evidence_id, bbox=box)

    def text(self, layer: str, preferred_id: Any, x: float, top: float,
             lines: Sequence[str], size: float = 14, fill: str = "#0f172a",
             anchor: str = "start", weight: str | int = "normal",
             object_type: str = "label", object_id: Any = None, evidence_id: Any = None,
             paint_order: bool = False, extra: dict[str, Any] | None = None) -> str:
        values = [str(line) for line in lines] or [""]
        line_height = self.metrics.line_height(size)
        tspans = []
        for index, line in enumerate(values):
            dy = 0 if index == 0 else line_height
            tspans.append(
                f'<tspan x="{_fmt(x)}" dy="{_fmt(dy)}">{html.escape(line, quote=False)}</tspan>'
            )
        attrs: dict[str, Any] = {
            "x": x, "y": top + size, "font-size": size, "fill": fill,
            "text-anchor": anchor, "font-weight": weight,
        }
        # CairoSVG does not consistently honor paint-order; a heavy text stroke
        # can obscure small labels. Callers use a real background rectangle when
        # a label crosses geometry instead of relying on renderer-specific paint.
        attrs.update(extra or {})
        width = max((self.metrics.width(line, size) for line in values), default=0)
        left = x if anchor == "start" else x - width if anchor == "end" else x - width / 2
        bbox = _rect(left - 2, top - 1, width + 4, len(values) * line_height + 2)
        return self.add(layer, "text", preferred_id, attrs, "".join(tspans),
                        object_type=object_type, object_id=object_id,
                        evidence_id=evidence_id, bbox=bbox)

    def render(self, width: float, height: float, background: str) -> str:
        defs = "<defs>" + "".join(self.defs) + "</defs>"
        groups = []
        for name in self.layer_names:
            groups.append(f'<g id="{name}">' + "".join(self.layers[name]) + "</g>")
        family = html.escape(self.metrics.family, quote=True)
        return (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{_fmt(width)}" '
            f'height="{_fmt(height)}" viewBox="0 0 {_fmt(width)} {_fmt(height)}" '
            f'font-family="{family}" role="img">\n'
            + defs + "\n" + "\n".join(groups) + "\n</svg>\n"
        )


class OrthogonalRouter:
    """A* on a 10-unit base grid, augmented only by exact terminal coordinates."""

    def __init__(self, parts: list[dict[str, Any]], bounds: dict[str, float],
                 grid: float = 10, turn_penalty: float = 16,
                 obstacle_margin: float = 7, max_states: int = 180000) -> None:
        self.parts = parts
        self.bounds = bounds
        self.grid = grid
        self.turn_penalty = turn_penalty
        self.obstacles = [
            _rect(p["x"] - obstacle_margin, p["y"] - obstacle_margin,
                  p["w"] + 2 * obstacle_margin, p["h"] + 2 * obstacle_margin)
            for p in parts
        ]
        self.max_states = max_states
        self.reserved: list[tuple[list[float], list[float], str]] = []

    def reserve(self, points: Sequence[Sequence[float]], pipe_id: str) -> None:
        for index in range(max(0, len(points) - 1)):
            self.reserved.append((list(points[index]), list(points[index + 1]), pipe_id))

    def reserved_conflict(self, points: Sequence[Sequence[float]]) -> dict[str, Any] | None:
        for index in range(max(0, len(points) - 1)):
            for c, d, other_id in self.reserved:
                conflict = orthogonal_conflict(points[index], points[index + 1], c, d)
                if conflict:
                    return {"other_pipe": other_id, "segment": index, **conflict}
        return None

    @staticmethod
    def _crosses_actual(a: Sequence[float], b: Sequence[float], box: dict[str, float]) -> bool:
        """Strict positive-length interior intersection; touching a port is allowed."""
        x1, y1 = float(a[0]), float(a[1])
        x2, y2 = float(b[0]), float(b[1])
        eps = 1e-6
        left, right = box["x"], _right(box)
        top, bottom = box["y"], _bottom(box)
        if abs(y1 - y2) <= eps:
            if not (top + eps < y1 < bottom - eps):
                return False
            overlap = min(max(x1, x2), right) - max(min(x1, x2), left)
            return overlap > eps
        if abs(x1 - x2) <= eps:
            if not (left + eps < x1 < right - eps):
                return False
            overlap = min(max(y1, y2), bottom) - max(min(y1, y2), top)
            return overlap > eps
        return True

    def validate(self, points: Sequence[Sequence[float]]) -> str | None:
        for index in range(len(points) - 1):
            a, b = points[index], points[index + 1]
            if abs(a[0] - b[0]) > 1e-5 and abs(a[1] - b[1]) > 1e-5:
                return "non-orthogonal segment generated"
            for part in self.parts:
                if self._crosses_actual(a, b, part["bounds"]):
                    return f"segment crosses part interior: {part['id']}"
        return None

    @staticmethod
    def simplify(points: Sequence[Sequence[float]]) -> list[list[float]]:
        result: list[list[float]] = []
        for raw in points:
            p = _point(raw[0], raw[1])
            if result and abs(result[-1][0] - p[0]) < 1e-7 and abs(result[-1][1] - p[1]) < 1e-7:
                continue
            result.append(p)
            while len(result) >= 3:
                a, b, c = result[-3], result[-2], result[-1]
                abx, aby = b[0] - a[0], b[1] - a[1]
                bcx, bcy = c[0] - b[0], c[1] - b[1]
                cross = abx * bcy - aby * bcx
                dot = abx * bcx + aby * bcy
                if abs(cross) < 1e-6 and dot >= -1e-6:
                    result.pop(-2)
                else:
                    break
        return result

    def route(self, start: Sequence[float], end: Sequence[float],
              start_side: str, end_side: str, stub: float = 18) -> tuple[list[list[float]], dict[str, Any]]:
        sv = SIDE_VECTORS[start_side]
        ev = SIDE_VECTORS[end_side]
        s = (float(start[0]), float(start[1]))
        e = (float(end[0]), float(end[1]))
        s1 = (s[0] + sv[0] * stub, s[1] + sv[1] * stub)
        e1 = (e[0] + ev[0] * stub, e[1] + ev[1] * stub)
        meta: dict[str, Any] = {
            "grid": self.grid, "stub": stub, "start_side": start_side, "end_side": end_side,
        }
        for name, p in (("start", s), ("start_stub", s1), ("end", e), ("end_stub", e1)):
            if not (self.bounds["x"] - 1e-6 <= p[0] <= _right(self.bounds) + 1e-6 and
                    self.bounds["y"] - 1e-6 <= p[1] <= _bottom(self.bounds) + 1e-6):
                raise ValueError(f"{name} is outside routing bounds")

        def inside(point: tuple[float, float], box: dict[str, float]) -> bool:
            return (box["x"] - 1e-7 <= point[0] <= _right(box) + 1e-7 and
                    box["y"] - 1e-7 <= point[1] <= _bottom(box) + 1e-7)

        if any(inside(s1, box) for box in self.obstacles):
            raise ValueError("start stub is obstructed")
        if any(inside(e1, box) for box in self.obstacles):
            raise ValueError("end stub is obstructed")

        xmin, xmax = self.bounds["x"], _right(self.bounds)
        ymin, ymax = self.bounds["y"], _bottom(self.bounds)
        gx0 = math.ceil(xmin / self.grid) * self.grid
        gx1 = math.floor(xmax / self.grid) * self.grid
        gy0 = math.ceil(ymin / self.grid) * self.grid
        gy1 = math.floor(ymax / self.grid) * self.grid
        xs = {gx0 + i * self.grid for i in range(max(0, int(round((gx1 - gx0) / self.grid))) + 1)}
        ys = {gy0 + i * self.grid for i in range(max(0, int(round((gy1 - gy0) / self.grid))) + 1)}
        xs.update((s1[0], e1[0]))
        ys.update((s1[1], e1[1]))
        x_values = sorted(float(x) for x in xs if xmin - 1e-7 <= x <= xmax + 1e-7)
        y_values = sorted(float(y) for y in ys if ymin - 1e-7 <= y <= ymax + 1e-7)
        if not x_values or not y_values:
            raise ValueError("routing grid is empty")
        x_index = {round(x, 6): i for i, x in enumerate(x_values)}
        y_index = {round(y, 6): i for i, y in enumerate(y_values)}
        start_node = (x_index[round(s1[0], 6)], y_index[round(s1[1], 6)])
        goal_node = (x_index[round(e1[0], 6)], y_index[round(e1[1], 6)])

        # Only obstacles active on a given row/column need testing for an edge.
        horizontal = [
            [box for box in self.obstacles if box["y"] - 1e-7 <= y <= _bottom(box) + 1e-7]
            for y in y_values
        ]
        vertical = [
            [box for box in self.obstacles if box["x"] - 1e-7 <= x <= _right(box) + 1e-7]
            for x in x_values
        ]

        def clear(a: tuple[int, int], b: tuple[int, int]) -> bool:
            ax, ay = x_values[a[0]], y_values[a[1]]
            bx, by = x_values[b[0]], y_values[b[1]]
            if ay == by:
                lo, hi = min(ax, bx), max(ax, bx)
                for box in horizontal[a[1]]:
                    if min(hi, _right(box)) - max(lo, box["x"]) > 1e-7:
                        return False
            elif ax == bx:
                lo, hi = min(ay, by), max(ay, by)
                for box in vertical[a[0]]:
                    if min(hi, _bottom(box)) - max(lo, box["y"]) > 1e-7:
                        return False
            else:
                return False
            candidate_a = [ax, ay]
            candidate_b = [bx, by]
            for reserved_a, reserved_b, _ in self.reserved:
                if orthogonal_conflict(candidate_a, candidate_b, reserved_a, reserved_b):
                    return False
            return True

        directions = ((1, 0), (-1, 0), (0, 1), (0, -1))
        start_direction = sv
        start_state = (start_node, start_direction)
        best: dict[tuple[tuple[int, int], tuple[int, int]], float] = {start_state: 0.0}
        came: dict[tuple[tuple[int, int], tuple[int, int]], Any] = {}
        heap: list[tuple[float, float, int, Any]] = []
        counter = 0
        heuristic = abs(s1[0] - e1[0]) + abs(s1[1] - e1[1])
        heapq.heappush(heap, (heuristic, 0.0, counter, start_state))
        found = None
        visited = 0
        while heap:
            _, cost, _, state = heapq.heappop(heap)
            if cost > best.get(state, float("inf")) + 1e-7:
                continue
            node, previous_direction = state
            if node == goal_node:
                found = state
                break
            visited += 1
            if visited > self.max_states:
                raise ValueError("A* search limit exceeded")
            for direction in directions:
                nxt = (node[0] + direction[0], node[1] + direction[1])
                if not (0 <= nxt[0] < len(x_values) and 0 <= nxt[1] < len(y_values)):
                    continue
                if not clear(node, nxt):
                    continue
                dx = x_values[nxt[0]] - x_values[node[0]]
                dy = y_values[nxt[1]] - y_values[node[1]]
                distance = abs(dx) + abs(dy)
                if distance <= 1e-8:
                    continue
                turn = self.turn_penalty if direction != previous_direction else 0.0
                short_penalty = max(0.0, 8.0 - distance) * 8.0
                new_cost = cost + distance + turn + short_penalty
                next_state = (nxt, direction)
                if new_cost + 1e-7 < best.get(next_state, float("inf")):
                    best[next_state] = new_cost
                    came[next_state] = state
                    counter += 1
                    hx = x_values[nxt[0]]
                    hy = y_values[nxt[1]]
                    h = abs(hx - e1[0]) + abs(hy - e1[1])
                    heapq.heappush(heap, (new_cost + h, new_cost, counter, next_state))
        if found is None:
            raise ValueError("no obstacle-free orthogonal path")
        nodes = [found[0]]
        state = found
        while state != start_state:
            state = came[state]
            nodes.append(state[0])
        nodes.reverse()
        middle = [(x_values[i], y_values[j]) for i, j in nodes]
        points = self.simplify([s, s1] + middle[1:-1] + [e1, e])
        problem = self.validate(points)
        if problem:
            raise ValueError(problem)
        conflict = self.reserved_conflict(points)
        if conflict:
            raise ValueError("pipe intersects an already reserved pipe: " + json.dumps(conflict, ensure_ascii=False))
        lengths = [math.hypot(points[i + 1][0] - points[i][0], points[i + 1][1] - points[i][1])
                   for i in range(len(points) - 1)]
        meta.update({
            "turns": max(0, len(points) - 2),
            "states_visited": visited,
            "short_segments": sum(1 for length in lengths if length < 8 - 1e-6),
            "length": round(sum(lengths), 3),
        })
        return points, meta


class Renderer:
    def __init__(self, graph: dict[str, Any], out_dir: Path,
                 font: dict[str, Any], style: dict[str, Any]) -> None:
        if not isinstance(graph, dict):
            raise TypeError("graph must be a dict")
        self.source = graph
        self.out_dir = Path(out_dir)
        self.font = dict(font or {})
        self.style = dict(style or {})
        self.metrics = TextMetrics(self.font)
        self.margin = _positive(self.style.get("margin"), 48, 16)
        self.parts: list[dict[str, Any]] = []
        self.pipes: list[dict[str, Any]] = []
        self.steps: list[dict[str, Any]] = []
        self.route: dict[str, Any] = {}
        self.part_by_id: dict[str, dict[str, Any]] = {}
        self.interfaces: dict[tuple[str, str], dict[str, Any]] = {}
        self.warnings: list[str] = []
        self._local_overflow: list[dict[str, Any]] = []
        self.routing_failures: list[dict[str, Any]] = []
        self.route_failures: list[dict[str, Any]] = []
        self._pipe_errors: dict[str, list[str]] = {}
        self._part_name_lines: dict[str, list[str]] = {}
        self._step_draw: dict[int, dict[str, Any]] = {}
        self._route_draw: dict[str, Any] = {}
        self._label_boxes: list[dict[str, float]] = []
        self.builder = SVGBuilder(self.metrics)

    def normalize_shells(self) -> None:
        raw_parts = self.source.get("parts") or []
        if not isinstance(raw_parts, list):
            raise TypeError("graph.parts must be a list")
        used_part_ids: set[str] = set()
        for index, raw_value in enumerate(raw_parts):
            raw = copy.deepcopy(raw_value) if isinstance(raw_value, dict) else {"name": str(raw_value)}
            base = str(raw.get("id") or f"part_{index + 1}")
            part_id = base
            suffix = 2
            while part_id in used_part_ids:
                part_id = f"{base}_{suffix}"
                suffix += 1
            if part_id != base:
                self.warnings.append(f"Duplicate part id '{base}' normalized to '{part_id}'.")
            used_part_ids.add(part_id)
            raw["id"] = part_id
            raw["name"] = str(raw.get("name") or part_id)
            raw["kind"] = str(raw.get("kind") or "unit")
            raw["symbol"] = _part_symbol(raw)
            raw["subsystem"] = str(raw.get("subsystem") or "")
            raw["evidence_id"] = _evidence(raw.get("evidence_id"))
            raw["declared_position"] = {"x": raw.get("x"), "y": raw.get("y")}
            raw["interfaces"] = self._normalize_interfaces(raw, index)
            self.parts.append(raw)
            self.part_by_id[part_id] = raw

        raw_pipes = self.source.get("pipes") or []
        if not isinstance(raw_pipes, list):
            raise TypeError("graph.pipes must be a list")
        used_pipe_ids: set[str] = set()
        for index, raw_value in enumerate(raw_pipes):
            raw = copy.deepcopy(raw_value) if isinstance(raw_value, dict) else {}
            base = str(raw.get("id") or f"pipe_{index + 1}")
            pipe_id = base
            suffix = 2
            while pipe_id in used_pipe_ids:
                pipe_id = f"{base}_{suffix}"
                suffix += 1
            used_pipe_ids.add(pipe_id)
            raw["id"] = pipe_id
            role = str(raw.get("role") or "process").lower()
            if role not in ROLE_STYLES:
                self.warnings.append(f"Pipe {pipe_id}: unknown role '{role}' rendered as process.")
                role = "process"
            raw["role"] = role
            arrow = str(raw.get("arrow") or raw.get("direction") or "forward").lower()
            arrow = {"both": "bidirectional", "bidirectional": "bidirectional", "none": "none"}.get(arrow, arrow)
            if arrow not in ("forward", "none", "bidirectional"):
                self.warnings.append(f"Pipe {pipe_id}: unknown arrow '{arrow}' normalized to forward.")
                arrow = "forward"
            raw["arrow"] = arrow
            raw["medium"] = raw.get("medium")
            raw["channel"] = str(raw.get("channel") or "bulk").lower()
            if raw["channel"] not in CHANNEL_DASH:
                self.warnings.append(f"Pipe {pipe_id}: unknown channel '{raw['channel']}' rendered with its role line style.")
            for field in ("label", "flow", "condition"):
                if raw.get(field) is not None:
                    raw[field] = str(raw[field])
            raw["evidence_id"] = _evidence(raw.get("evidence_id"))
            raw["rank_excluded"] = role == "recycle"
            for endpoint in ("from", "to"):
                part_id, interface_id = self._parse_endpoint(raw, endpoint)
                raw[f"{endpoint}_part"] = part_id
                raw[f"{endpoint}_interface"] = interface_id
            raw["points"] = []
            self.pipes.append(raw)
            self._pipe_errors[pipe_id] = []
            if role == "waste" and not raw.get("to_part"):
                self._pipe_errors[pipe_id].append("waste pipe requires a declared destination part/outlet")

        raw_steps = self.source.get("steps") or []
        if not isinstance(raw_steps, list):
            raise TypeError("graph.steps must be a list")
        for index, value in enumerate(raw_steps):
            raw = copy.deepcopy(value) if isinstance(value, dict) else {"text": str(value)}
            if "no" in raw:
                raw["input_no_ignored"] = raw.get("no")
            raw["no"] = index + 1
            raw["text"] = str(raw.get("text") or "")
            if raw.get("evidence_id") is None and raw.get("source") is not None:
                raw["evidence_id"] = _evidence(raw.get("source"))
            else:
                raw["evidence_id"] = _evidence(raw.get("evidence_id"))
            raw["source"] = raw.get("source") or raw.get("evidence_id")
            raw["part_ids"] = [str(v) for v in (raw.get("part_ids") or [])]
            raw["pipe_ids"] = [str(v) for v in (raw.get("pipe_ids") or [])]
            self.steps.append(raw)
        self.route = self._normalize_route(self.source.get("route") or {})

    def _normalize_interfaces(self, part: dict[str, Any], part_index: int) -> list[dict[str, Any]]:
        values: list[Any] = []
        for key in ("interface", "interfaces"):
            raw = part.get(key)
            if isinstance(raw, dict):
                if any(k in raw for k in ("id", "name", "side", "x", "y", "offset")):
                    values.append(raw)
                else:
                    for item_id, item in raw.items():
                        if isinstance(item, dict):
                            values.append({"id": item_id, **item})
                        else:
                            values.append({"id": item_id, "name": str(item)})
            elif isinstance(raw, list):
                values.extend(raw)
        result: list[dict[str, Any]] = []
        used: set[str] = set()
        for index, value in enumerate(values):
            declared = copy.deepcopy(value) if isinstance(value, dict) else {"name": str(value)}
            item = copy.deepcopy(declared)
            base = str(item.get("id") or item.get("name") or f"port_{index + 1}")
            item_id = base
            suffix = 2
            while item_id in used:
                item_id = f"{base}_{suffix}"
                suffix += 1
            used.add(item_id)
            item["id"] = item_id
            item["name"] = str(item.get("name") or item_id)
            side = str(item.get("side") or ("left" if index % 2 == 0 else "right")).lower()
            if side not in SIDES:
                self.warnings.append(f"Part {part['id']} interface {item_id}: invalid side normalized to left.")
                side = "left"
            item["side"] = side
            item["direction"] = str(item.get("direction") or "unknown").lower()
            item["cardinality"] = str(item.get("cardinality") or "one").lower()
            item["implicit"] = False
            item["declared"] = declared
            result.append(item)
        if not result:
            # Geometric anchors only, explicitly marked implicit; no new part is invented.
            for item_id, side in (("in", "left"), ("out", "right")):
                result.append({"id": item_id, "name": item_id, "side": side,
                               "implicit": True, "declared": {}})
        return result

    def _parse_endpoint(self, pipe: dict[str, Any], endpoint: str) -> tuple[str | None, str | None]:
        explicit_part = pipe.get(f"{endpoint}_part")
        explicit_interface = pipe.get(f"{endpoint}_interface")
        value = pipe.get(endpoint)
        part_id = str(explicit_part) if explicit_part is not None else None
        interface_id = str(explicit_interface) if explicit_interface is not None else None
        if isinstance(value, dict):
            part_id = part_id or (str(value.get("part") or value.get("part_id"))
                                  if value.get("part") or value.get("part_id") else None)
            interface_id = interface_id or (str(value.get("interface") or value.get("port") or value.get("id"))
                                            if value.get("interface") or value.get("port") or value.get("id") else None)
        elif isinstance(value, str) and value:
            if part_id is None:
                if value in self.part_by_id:
                    part_id = value
                else:
                    matches = [pid for pid in self.part_by_id if value.startswith(pid + ".")]
                    if matches:
                        matched = max(matches, key=len)
                        part_id = matched
                        interface_id = interface_id or value[len(matched) + 1:]
                    elif "." in value:
                        possible_part, possible_interface = value.rsplit(".", 1)
                        part_id, interface_id = possible_part, interface_id or possible_interface
                    else:
                        part_id = value
        return part_id, interface_id

    @staticmethod
    def _route_item(value: Any, prefix: str, index: int, phase_id: str,
                    used: set[str]) -> dict[str, Any]:
        item = copy.deepcopy(value) if isinstance(value, dict) else {"text": str(value)}
        base = str(item.get("id") or f"{prefix}_{index + 1}")
        item_id = base
        suffix = 2
        while item_id in used:
            item_id = f"{base}_{suffix}"
            suffix += 1
        used.add(item_id)
        item["id"] = item_id
        item["text"] = str(item.get("text") or "")
        item["evidence_id"] = _evidence(item.get("evidence_id"))
        item["phase_id"] = phase_id
        return item

    def _normalize_route(self, value: dict[str, Any]) -> dict[str, Any]:
        route = copy.deepcopy(value) if isinstance(value, dict) else {}
        phases_raw = route.get("phases") or []
        if not isinstance(phases_raw, list):
            raise TypeError("graph.route.phases must be a list")
        phases: list[dict[str, Any]] = []
        used_phases: set[str] = set()
        used_items: set[str] = set()
        for index, raw_value in enumerate(phases_raw):
            raw = copy.deepcopy(raw_value) if isinstance(raw_value, dict) else {"name": str(raw_value)}
            base = str(raw.get("id") or f"phase_{index + 1}")
            phase_id = base
            suffix = 2
            while phase_id in used_phases:
                phase_id = f"{base}_{suffix}"
                suffix += 1
            used_phases.add(phase_id)
            raw["id"] = phase_id
            raw["name"] = str(raw.get("name") or phase_id)
            raw["evidence_id"] = _evidence(raw.get("evidence_id"))
            for field in ("goal", "milestone"):
                field_value = raw.get(field)
                if isinstance(field_value, dict):
                    raw[field] = str(field_value.get("text") or "")
                    raw[f"{field}_evidence_id"] = _evidence(
                        field_value.get("evidence_id", raw.get("evidence_id")))
                else:
                    raw[field] = "" if field_value is None else str(field_value)
                    raw[f"{field}_evidence_id"] = _evidence(raw.get("evidence_id"))
            raw["methods"] = [self._route_item(item, f"{phase_id}_method", i, phase_id, used_items)
                              for i, item in enumerate(raw.get("methods") or [])]
            raw["outputs"] = [self._route_item(item, f"{phase_id}_output", i, phase_id, used_items)
                              for i, item in enumerate(raw.get("outputs") or [])]
            phases.append(raw)
        route["phases"] = phases
        dependencies = []
        for index, raw_value in enumerate(route.get("dependencies") or []):
            if not isinstance(raw_value, dict):
                continue
            dep = copy.deepcopy(raw_value)
            dep["id"] = str(dep.get("id") or f"dependency_{index + 1}")
            dep["from"] = str(dep.get("from") or "")
            dep["to"] = str(dep.get("to") or "")
            dep["label"] = str(dep.get("label") or "")
            dep["evidence_id"] = _evidence(dep.get("evidence_id"))
            dependencies.append(dep)
        route["dependencies"] = dependencies
        return route

    def compute_ranks(self) -> None:
        index = {part["id"]: i for i, part in enumerate(self.parts)}
        predecessors: dict[str, set[str]] = {part["id"]: set() for part in self.parts}
        successors: dict[str, set[str]] = {part["id"]: set() for part in self.parts}
        for pipe in self.pipes:
            if pipe["role"] == "recycle":
                continue
            a, b = pipe.get("from_part"), pipe.get("to_part")
            if a in index and b in index and a != b:
                predecessors[b].add(a)
                successors[a].add(b)
        remaining = set(index)
        ranks: dict[str, int] = {}
        while remaining:
            ready = sorted((pid for pid in remaining if not (predecessors[pid] & remaining)),
                           key=lambda pid: index[pid])
            if not ready:
                # A directed non-recycle cycle has no topological order.  Keep input
                # order for the remaining component and make the limitation explicit.
                ready = [min(remaining, key=lambda pid: index[pid])]
                self.warnings.append("Non-recycle directed cycle detected; stable input order used for its ranks.")
            for pid in ready:
                done_predecessors = [ranks[p] for p in predecessors[pid] if p in ranks]
                ranks[pid] = max(done_predecessors) + 1 if done_predecessors else 0
                remaining.remove(pid)
        for part in self.parts:
            part["rank"] = ranks.get(part["id"], 0)

    def _prepare_dimensions(self) -> None:
        for part in self.parts:
            explicit_w = part.get("w") is not None
            explicit_h = part.get("h") is not None
            width = _positive(part.get("w"), 176, 48)
            top_bottom = sum(1 for item in part["interfaces"] if item["side"] in ("top", "bottom"))
            if not explicit_w:
                width = max(width, 40 + top_bottom * 34)
            name_lines = self.metrics.wrap(part["name"], width - 22, 15)
            kind_lines = self.metrics.wrap(part["kind"].replace("_", " "), width - 22, 10)
            side_count = max(sum(1 for item in part["interfaces"] if item["side"] == side)
                             for side in ("left", "right"))
            symbol_space = 32 if part["symbol"] != "unit" else 0
            natural_height = max(82 + symbol_space, 28 + len(name_lines) * self.metrics.line_height(15) +
                                 len(kind_lines) * self.metrics.line_height(10) + symbol_space,
                                 28 + side_count * 25)
            height = _positive(part.get("h"), natural_height, 36)
            part["w"], part["h"] = width, height
            part["explicit_w"], part["explicit_h"] = explicit_w, explicit_h
            self._part_name_lines[part["id"]] = name_lines

    def _initial_width(self) -> float:
        canvas = self.source.get("canvas") or {}
        width = _positive(canvas.get("width"), 1200, 400)
        phase_count = len(self.route.get("phases") or [])
        if phase_count:
            route_width = (2 * self.margin + 32 + 96 + phase_count * 240 +
                           max(0, phase_count - 1) * 110)
            width = max(width, route_width)
        if self.steps:
            width = max(width, 760 + 2 * self.margin)
        rank_width: dict[int, float] = {}
        for part in self.parts:
            rank_width[part["rank"]] = max(rank_width.get(part["rank"], 0), part["w"])
        if rank_width:
            width = max(width, 2 * self.margin + sum(rank_width.values()) +
                        max(0, len(rank_width) - 1) * 130)
        for part in self.parts:
            if part.get("x") is not None:
                width = max(width, _finite(part.get("x"), 0) + part["w"] + self.margin)
        return width

    def layout_parts(self, content_top: float) -> float:
        # Dimensions were prepared before title/canvas measurement in run().
        width = self._initial_width()
        # Rank origins are based on the widest item in each directed rank.
        rank_width: dict[int, float] = {}
        for part in self.parts:
            rank_width[part["rank"]] = max(rank_width.get(part["rank"], 0), part["w"])
        origins: dict[int, float] = {}
        cursor = self.margin
        for rank in sorted(rank_width):
            origins[rank] = cursor
            cursor += rank_width[rank] + 130
        for part in self.parts:
            part["layout"] = {"rank_origin_x": origins[part["rank"]],
                              "explicit_x": part.get("x") is not None,
                              "explicit_y": part.get("y") is not None}
        occupied: list[dict[str, float]] = []
        rank_cursor: dict[int, float] = {}
        ordered = sorted(self.parts, key=lambda p: (not (p.get("x") is not None and p.get("y") is not None),
                                                    p["rank"], self.parts.index(p)))
        for part in ordered:
            explicit_x = part.get("x") is not None
            explicit_y = part.get("y") is not None
            x = _finite(part.get("x"), origins[part["rank"]]) if explicit_x else origins[part["rank"]]
            default_y = max(content_top, rank_cursor.get(part["rank"], content_top))
            y = _finite(part.get("y"), default_y) if explicit_y else default_y
            box = _rect(x, y, part["w"], part["h"])
            if not explicit_y:
                while any(_overlap(box, other, 30) for other in occupied):
                    y = max(_bottom(other) + 30 for other in occupied if _overlap(box, other, 30))
                    box = _rect(x, y, part["w"], part["h"])
            elif not explicit_x:
                # An explicitly supplied y remains fixed; only the automatic x moves.
                while any(_overlap(box, other, 20) for other in occupied):
                    x = min(_right(other) + 20 for other in occupied if _overlap(box, other, 20))
                    box = _rect(x, y, part["w"], part["h"])
            if explicit_x and explicit_y and any(_overlap(box, other) for other in occupied):
                self.warnings.append(f"Explicit position of part {part['id']} overlaps another part.")
            part["x"], part["y"] = x, y
            part["bounds"] = _rect(x, y, part["w"], part["h"])
            part["layout"]["rank_origin_x"] = origins[part["rank"]]
            occupied.append(box)
            rank_cursor[part["rank"]] = max(rank_cursor.get(part["rank"], content_top), _bottom(box) + 54)
            width = max(width, _right(box) + self.margin)
        return width

    def position_interfaces(self) -> None:
        for part in self.parts:
            by_side = {side: [item for item in part["interfaces"] if item["side"] == side]
                       for side in SIDES}
            for side, items in by_side.items():
                for index, item in enumerate(items):
                    declared = item.get("declared") or {}
                    absolute = bool(declared.get("absolute") or declared.get("coordinate_space") == "absolute")
                    if side in ("left", "right"):
                        coordinate = declared.get("offset", declared.get("y"))
                        if coordinate is None:
                            coordinate = part["h"] * (index + 1) / (len(items) + 1)
                            y = part["y"] + _finite(coordinate, part["h"] / 2)
                        else:
                            y = _finite(coordinate, part["y"] + part["h"] / 2) if absolute else part["y"] + _finite(coordinate, part["h"] / 2)
                        x = part["x"] if side == "left" else part["x"] + part["w"]
                    else:
                        coordinate = declared.get("offset", declared.get("x"))
                        if coordinate is None:
                            coordinate = part["w"] * (index + 1) / (len(items) + 1)
                            x = part["x"] + _finite(coordinate, part["w"] / 2)
                        else:
                            x = _finite(coordinate, part["x"] + part["w"] / 2) if absolute else part["x"] + _finite(coordinate, part["w"] / 2)
                        y = part["y"] if side == "top" else part["y"] + part["h"]
                    item["x"], item["y"] = round(x, 3), round(y, 3)
                    item["absolute"] = True
                    item["part_id"] = part["id"]
                    off_boundary = ((side in ("left", "right") and
                                     not part["y"] - 1e-6 <= y <= part["y"] + part["h"] + 1e-6) or
                                    (side in ("top", "bottom") and
                                     not part["x"] - 1e-6 <= x <= part["x"] + part["w"] + 1e-6))
                    if off_boundary:
                        self._local_overflow.append({
                            "svg_id": None, "object_type": "interface",
                            "object_id": f"{part['id']}.{item['id']}",
                            "reason": "declared interface offset extends beyond its part side",
                        })
                    self.interfaces[(part["id"], item["id"])] = item
            # A compact explicit map is kept alongside the detailed interface list.
            # Its absolute coordinates are the only permissible pipe endpoints.
            part["interface"] = {
                item["id"]: {"side": item["side"], "x": item["x"], "y": item["y"],
                             "absolute": True, "implicit": item.get("implicit", False)}
                for item in part["interfaces"]
            }

    def _select_interface(self, part: dict[str, Any], interface_id: str | None,
                          endpoint: str) -> dict[str, Any] | None:
        values = part["interfaces"]
        if interface_id:
            return next((item for item in values if item["id"] == interface_id or item["name"] == interface_id), None)
        preferred_name = "out" if endpoint == "from" else "in"
        preferred_side = "right" if endpoint == "from" else "left"
        return (next((item for item in values if item["id"] == preferred_name), None) or
                next((item for item in values if item["side"] == preferred_side), None) or
                (values[0] if values else None))

    def resolve_endpoints(self) -> None:
        for pipe in self.pipes:
            errors = self._pipe_errors[pipe["id"]]
            selected: dict[str, dict[str, Any]] = {}
            for endpoint in ("from", "to"):
                part_id = pipe.get(f"{endpoint}_part")
                interface_id = pipe.get(f"{endpoint}_interface")
                part = self.part_by_id.get(part_id or "")
                if part is None:
                    errors.append(f"{endpoint} part is missing or undeclared: {part_id!r}")
                    continue
                if not interface_id:
                    errors.append(f"{endpoint} interface id must be explicitly supplied on part {part_id}; automatic in/out selection is forbidden")
                    continue
                interface = next((item for item in part["interfaces"]
                                  if item["id"] == interface_id or item["name"] == interface_id), None)
                if interface is None:
                    errors.append(f"{endpoint} interface is not declared on part {part_id}: {interface_id!r}")
                    continue
                pipe[f"{endpoint}_interface"] = interface["id"]
                selected[endpoint] = interface
                pipe[f"{endpoint}_absolute"] = _point(interface["x"], interface["y"])
                pipe[f"{endpoint}_side"] = interface["side"]
            if not errors:
                pipe["_start_interface"] = selected["from"]
                pipe["_end_interface"] = selected["to"]

    def route_pipes(self, apparatus_bounds: dict[str, float]) -> None:
        original = copy.deepcopy(self.pipes)
        base_errors = copy.deepcopy(self._pipe_errors)
        original_index = {pipe["id"]: index for index, pipe in enumerate(original)}
        ids = [pipe["id"] for pipe in original]

        def distance(pipe: dict[str, Any]) -> float:
            try:
                return abs(pipe["from_absolute"][0] - pipe["to_absolute"][0]) + abs(pipe["from_absolute"][1] - pipe["to_absolute"][1])
            except (KeyError, IndexError, TypeError):
                return 0.0

        priority = {"recycle": 0, "waste": 1, "feed": 2, "process": 3, "energy": 4, "information": 5}
        strategies = [
            ("input_order", ids),
            ("special_outlets_first", sorted(ids, key=lambda pid: (priority.get(next(p for p in original if p["id"] == pid)["role"], 9), original_index[pid]))),
            ("longest_first", sorted(ids, key=lambda pid: (-distance(next(p for p in original if p["id"] == pid)), original_index[pid]))),
            ("reverse_order", list(reversed(ids))),
        ]
        unique_strategies = []
        seen_orders = set()
        for name, order in strategies:
            key = tuple(order)
            if key not in seen_orders:
                unique_strategies.append((name, order))
                seen_orders.add(key)
        stub = min(20, max(16, _finite(self.style.get("stub_length"), 18)))
        best: list[dict[str, Any]] | None = None
        best_score: tuple[float, ...] | None = None
        self.routing_attempts = []
        for strategy_name, order in unique_strategies:
            router = OrthogonalRouter(
                self.parts, apparatus_bounds, grid=10,
                turn_penalty=_positive(self.style.get("turn_penalty"), 16, 0),
                obstacle_margin=_positive(self.style.get("obstacle_margin"), 7, 2),
                max_states=int(_positive(self.style.get("router_max_states"), 180000, 1000)),
            )
            working = copy.deepcopy(original)
            by_id = {pipe["id"]: pipe for pipe in working}
            for pipe_id in order:
                pipe = by_id[pipe_id]
                errors = list(base_errors.get(pipe_id, []))
                if not errors:
                    try:
                        points, info = router.route(pipe["from_absolute"], pipe["to_absolute"],
                                                    pipe["from_side"], pipe["to_side"], stub)
                        points[0] = list(pipe["from_absolute"])
                        points[-1] = list(pipe["to_absolute"])
                        problem = router.validate(points)
                        if problem:
                            raise ValueError(problem)
                        conflict = router.reserved_conflict(points)
                        if conflict:
                            raise ValueError("pipe intersects an already reserved pipe: " + json.dumps(conflict, ensure_ascii=False))
                        pipe["points"] = points
                        pipe["routing"] = {"status": "routed", "strategy": strategy_name, **info}
                        router.reserve(points, pipe_id)
                    except Exception as exc:
                        errors.append(str(exc))
                if errors:
                    pipe["points"] = []
                    pipe["routing"] = {"status": "failed", "grid": 10, "strategy": strategy_name,
                                       "reason": "; ".join(dict.fromkeys(errors))}
            successful = sum(1 for pipe in working if pipe["points"])
            total_length = sum((pipe.get("routing") or {}).get("length", 0) for pipe in working)
            turns = sum((pipe.get("routing") or {}).get("turns", 0) for pipe in working)
            score = (successful, -round(total_length, 3), -turns)
            self.routing_attempts.append({"strategy": strategy_name, "pipes_closed": successful,
                                          "pipes_total": len(working), "length": round(total_length, 3), "turns": turns})
            if best is None or score > best_score:
                best, best_score = copy.deepcopy(working), score
        self.pipes = sorted(best or original, key=lambda pipe: original_index[pipe["id"]])
        self.routing_failures = []
        for pipe in self.pipes:
            pipe.pop("_start_interface", None)
            pipe.pop("_end_interface", None)
            if not pipe["points"]:
                failure = {"pipe_id": pipe["id"], "reason": (pipe.get("routing") or {}).get("reason", "unresolved endpoints")}
                pipe["routing"] = {"status": "failed", "grid": 10, "failure": failure,
                                   "strategy": (pipe.get("routing") or {}).get("strategy")}
                self.routing_failures.append(failure)

    def layout_steps(self, y: float, width: float) -> float:
        if not self.steps:
            return y
        x = self.margin
        panel_width = width - 2 * self.margin
        title_height = 44
        header_height = 34
        number_width = 48
        evidence_width = min(180, panel_width * 0.19)
        refs_width = min(230, panel_width * 0.25)
        text_width = panel_width - number_width - evidence_width - refs_width
        rows_y = y + title_height + header_height
        cursor = rows_y
        for step in self.steps:
            step_lines = self.metrics.wrap(step["text"], text_width - 20, 13)
            evidence_lines = self.metrics.wrap(str(step.get("evidence_id") or ""), evidence_width - 16, 10.5)
            references = []
            if step["part_ids"]:
                references.append("Parts: " + ", ".join(step["part_ids"]))
            if step["pipe_ids"]:
                references.append("Pipes: " + ", ".join(step["pipe_ids"]))
            reference_lines: list[str] = []
            for line in references:
                reference_lines.extend(self.metrics.wrap(line, refs_width - 16, 10.5))
            line_count = max(len(step_lines), len(evidence_lines), len(reference_lines), 1)
            row_height = max(44, line_count * self.metrics.line_height(13) + 18)
            step["layout"] = {"x": x, "y": cursor, "width": panel_width, "height": row_height}
            self._step_draw[step["no"]] = {
                "step_lines": step_lines, "evidence_lines": evidence_lines,
                "reference_lines": reference_lines, "columns": {
                    "number": number_width, "text": text_width,
                    "evidence": evidence_width, "references": refs_width,
                },
            }
            cursor += row_height
        height = title_height + header_height + (cursor - rows_y) + 14
        self._step_draw["panel"] = _rect(x, y, panel_width, height)
        return y + height

    def layout_route(self, y: float, width: float) -> float:
        phases = self.route.get("phases") or []
        if not phases:
            self.route["layout"] = None
            self._route_draw = {"panel": None, "phases": {}, "rows": {}, "transitions": []}
            return y
        panel = _rect(self.margin, y, width - 2 * self.margin, 0)
        inner_x = panel["x"] + 16
        inner_width = panel["width"] - 32
        title_height = 44
        dependencies = self.route.get("dependencies") or []
        dependency_band = max(0, len(dependencies)) * 27 + (10 if dependencies else 0)
        header_y = y + title_height + dependency_band
        label_width = 96
        gap = min(110, max(70, inner_width * 0.07))
        column_width = min(280, max(180, (inner_width - label_width - (len(phases) - 1) * gap) / len(phases)))
        matrix_width = label_width + len(phases) * column_width + (len(phases) - 1) * gap
        columns_x = inner_x + label_width
        header_height = 0
        for index, phase in enumerate(phases):
            x = columns_x + index * (column_width + gap)
            lines = self.metrics.wrap(phase["name"], column_width - 20, 14)
            h = max(54, len(lines) * self.metrics.line_height(14) + 24)
            header_height = max(header_height, h)
            phase["layout"] = {"x": x, "header_y": header_y, "column_width": column_width,
                               "cells": {}}
            self._route_draw.setdefault("phase_lines", {})[phase["id"]] = lines
        rows_y = header_y + header_height + 10
        transition_specs = []
        for index in range(len(phases) - 1):
            source = phases[index]
            target = phases[index + 1]
            label = source["milestone"] or target["milestone"]
            evidence = (source.get("milestone_evidence_id") if source["milestone"]
                        else target.get("milestone_evidence_id"))
            transition_specs.append({"id": f"transition_{index + 1}", "from": source["id"],
                                     "to": target["id"], "label": label, "evidence_id": evidence})
        row_names = ("goal", "methods", "outputs", "milestone")
        row_layout: dict[str, dict[str, Any]] = {}
        cursor = rows_y
        for row_name in row_names:
            draw: dict[str, Any] = {"cells": {}, "item_lines": {}}
            max_height = 58 if row_name == "goal" else 70
            for phase in phases:
                x = phase["layout"]["x"]
                content: list[str] = []
                if row_name in ("goal", "milestone"):
                    content = self.metrics.wrap(phase[row_name], column_width - 20, 12)
                    draw["item_lines"][phase["id"]] = content
                    content_height = len(content) * self.metrics.line_height(12) + 18
                else:
                    content_height = 12
                    for item in phase[row_name]:
                        lines = self.metrics.wrap("• " + item["text"], column_width - 20, 12)
                        draw["item_lines"][item["id"]] = lines
                        content_height += len(lines) * self.metrics.line_height(12) + 8
                if row_name == "milestone":
                    content_height += 28
                max_height = max(max_height, content_height)
                draw["cells"][phase["id"]] = _rect(x, cursor, column_width, 0)
            if row_name == "milestone":
                for transition in transition_specs:
                    lines = self.metrics.wrap(transition["label"], gap - 12, 10.5)
                    transition["lines"] = lines
                    max_height = max(max_height, len(lines) * self.metrics.line_height(10.5) + 44)
            for phase in phases:
                box = draw["cells"][phase["id"]]
                box["height"] = max_height
                phase["layout"]["cells"][row_name] = dict(box)
            draw.update({"y": cursor, "height": max_height})
            row_layout[row_name] = draw
            cursor += max_height
        matrix_bottom = cursor
        panel["height"] = matrix_bottom - y + 16
        self.route["layout"] = {
            **panel, "header_y": header_y, "header_height": header_height,
            "rows_y": rows_y, "row_order": list(row_names), "row_label_width": label_width,
            "column_width": column_width, "stage_gap": gap, "matrix_width": matrix_width,
            "row_heights": {name: row_layout[name]["height"] for name in row_names},
        }
        # Resolve optional explicit dependencies to declared phases or their items.
        phase_for_object = {phase["id"]: phase["id"] for phase in phases}
        for phase in phases:
            for item in phase["methods"] + phase["outputs"]:
                phase_for_object[item["id"]] = phase["id"]
        dependency_draw = []
        for index, dep in enumerate(dependencies):
            from_phase = phase_for_object.get(dep["from"])
            to_phase = phase_for_object.get(dep["to"])
            if not from_phase or not to_phase:
                self.route_failures.append({"dependency_id": dep["id"],
                                            "reason": "dependency endpoint is not a declared phase/method/output"})
                dep["points"] = []
                continue
            source = next(p for p in phases if p["id"] == from_phase)
            target = next(p for p in phases if p["id"] == to_phase)
            sx = source["layout"]["x"] + column_width / 2
            tx = target["layout"]["x"] + column_width / 2
            dep_y = header_y - 12 - (len(dependencies) - 1 - index) * 27
            if from_phase == to_phase:
                points = [[sx, header_y], [sx, dep_y], [sx + 28, dep_y], [sx + 28, header_y]]
            else:
                points = [[sx, header_y], [sx, dep_y], [tx, dep_y], [tx, header_y]]
            dep["points"] = [_point(*point) for point in points]
            dep["from_phase"] = from_phase
            dep["to_phase"] = to_phase
            dependency_draw.append({"dependency": dep, "label_x": (sx + tx) / 2 if from_phase != to_phase else sx + 14,
                                    "label_y": dep_y - 24,
                                    "lines": self.metrics.wrap(dep["label"], max(80, abs(tx - sx) - 12), 10.5)})
        for transition in transition_specs:
            source = next(p for p in phases if p["id"] == transition["from"])
            target = next(p for p in phases if p["id"] == transition["to"])
            row = row_layout["milestone"]
            transition["points"] = [
                _point(_right(row["cells"][source["id"]]) + 8, row["y"] + row["height"] - 18),
                _point(row["cells"][target["id"]]["x"] - 8, row["y"] + row["height"] - 18),
            ]
        self._route_draw = {
            "panel": panel, "phase_lines": self._route_draw.get("phase_lines", {}),
            "rows": row_layout, "transitions": transition_specs,
            "dependencies": dependency_draw,
        }
        return _bottom(panel)

    def _pipe_label(self, pipe: dict[str, Any], apparatus: dict[str, float]) -> None:
        label = str(pipe.get("label") or pipe.get("medium") or "")
        for field in ("flow", "condition"):
            value = str(pipe.get(field) or "").strip()
            if value and value not in label:
                label = f"{label} | {value}" if label else value
        if not label or not pipe["points"]:
            return
        points = pipe["points"]
        segments = [(math.hypot(points[i + 1][0] - points[i][0], points[i + 1][1] - points[i][1]), i)
                    for i in range(len(points) - 1)]
        if not segments:
            return
        _, index = max(segments, key=lambda value: (value[0], -value[1]))
        a, b = points[index], points[index + 1]
        lines = self.metrics.wrap(label, 170, 11)
        text_width, text_height = self.metrics.block_size(lines, 11)
        horizontal = abs(a[1] - b[1]) < 1e-6

        def crosses_any_pipe(box: dict[str, float]) -> bool:
            for other in self.pipes:
                other_points = other.get("points") or []
                for segment_index in range(max(0, len(other_points) - 1)):
                    c, d = other_points[segment_index], other_points[segment_index + 1]
                    if abs(c[1] - d[1]) < 1e-6:
                        hit = box["y"] - 3 <= c[1] <= _bottom(box) + 3 and min(_right(box), max(c[0], d[0])) - max(box["x"], min(c[0], d[0])) > 0
                    else:
                        hit = box["x"] - 3 <= c[0] <= _right(box) + 3 and min(_bottom(box), max(c[1], d[1])) - max(box["y"], min(c[1], d[1])) > 0
                    if hit:
                        return True
            return False

        candidates: list[tuple[float, float, str]] = []
        for fraction in (0.5, 0.25, 0.75, 0.1, 0.9):
            for offset in (14, -14, 28, -28, 44, -44, 60, -60):
                if horizontal:
                    x = a[0] + (b[0] - a[0]) * fraction
                    top = (a[1] - offset - text_height) if offset > 0 else (a[1] - offset)
                    candidates.append((x, top, "middle"))
                else:
                    y = a[1] + (b[1] - a[1]) * fraction - text_height / 2
                    x = a[0] + offset
                    candidates.append((x, y, "start" if offset > 0 else "end"))
        chosen = None
        for x, top, anchor in candidates:
            left = x if anchor == "start" else x - text_width if anchor == "end" else x - text_width / 2
            box = _rect(left - 3, top - 2, text_width + 6, text_height + 4)
            if box["x"] < apparatus["x"] or _right(box) > _right(apparatus):
                continue
            if box["y"] < apparatus["y"] or _bottom(box) > _bottom(apparatus):
                continue
            if any(_overlap(box, p["bounds"], 2) for p in self.parts):
                continue
            if any(_overlap(box, other, 4) for other in self._label_boxes):
                continue
            if crosses_any_pipe(box):
                continue
            chosen = (x, top, anchor, box)
            break
        if chosen is None:
            # Keep the label with its object and expose the unresolved placement;
            # never silently discard a source-bearing medium label.
            x, top, anchor = candidates[0]
            left = x - text_width / 2 if anchor == "middle" else x
            chosen = (x, top, anchor, _rect(left, top, text_width, text_height))
            self.warnings.append(f"Pipe {pipe['id']}: no collision-free label position was found.")
        x, top, anchor, box = chosen
        self._label_boxes.append(box)
        pipe["label_position"] = {"x": round(x, 3), "y": round(top, 3),
                                  "anchor": anchor, "lines": lines}
        self.builder.rect("layer-labels", f"pipe-{pipe['id']}-label-background", box,
                          "#ffffff", "none", object_type="pipe_label_background",
                          object_id=pipe["id"], evidence_id=pipe.get("evidence_id"), radius=2)
        self.builder.text("layer-labels", f"pipe-{pipe['id']}-label", x, top, lines,
                          11, "#0f172a", anchor, "normal", "pipe_label", pipe["id"],
                          pipe.get("evidence_id"), paint_order=False)

    def _render_part_symbol(self, part: dict[str, Any]) -> None:
        """Draw a small native vector pictogram without changing scientific topology."""
        symbol = part.get("symbol") or "unit"
        if symbol == "unit":
            return
        b = self.builder
        cx = part["x"] + part["w"] / 2
        cy = part["y"] + part["h"] - 19
        bottom_ports = [item for item in part["interfaces"] if item.get("side") == "bottom"]
        if bottom_ports:
            top_left_occupied = any(item.get("side") == "top" and item.get("x", 0) < part["x"] + part["w"] * 0.35
                                    for item in part["interfaces"])
            cx = part["x"] + (part["w"] - 24 if top_left_occupied else 24)
            cy = part["y"] + 23
        part["symbol_position"] = {"x": round(cx, 3), "y": round(cy, 3), "avoids_bottom_ports": bool(bottom_ports)}
        stroke, fill = "#1e40af", "#eff6ff"
        evidence = part.get("evidence_id")
        oid = part["id"]

        def circle(suffix: str, x: float, y: float, radius: float, color: str = fill) -> None:
            b.circle("layer-parts", f"part-{oid}-symbol-{suffix}", x, y, radius, color, stroke,
                     "part_symbol", oid, evidence)

        def line(suffix: str, a: Sequence[float], z: Sequence[float], dash: str | None = None) -> None:
            b.line("layer-parts", f"part-{oid}-symbol-{suffix}", a, z, stroke, 1.4,
                   "part_symbol", oid, evidence, {"stroke-dasharray": dash})

        def polygon(suffix: str, points: Sequence[Sequence[float]], color: str = fill) -> None:
            b.polygon("layer-parts", f"part-{oid}-symbol-{suffix}", points, color, stroke, 1.4,
                      "part_symbol", oid, evidence)

        if symbol == "pump":
            circle("body", cx, cy, 12)
            polygon("impeller", [[cx - 5, cy - 7], [cx + 8, cy], [cx - 5, cy + 7]], "#bfdbfe")
            line("axis", [cx - 15, cy], [cx - 12, cy])
            line("shaft", [cx + 12, cy], [cx + 16, cy])
        elif symbol == "valve":
            polygon("left", [[cx - 14, cy - 9], [cx, cy], [cx - 14, cy + 9]])
            polygon("right", [[cx + 14, cy - 9], [cx, cy], [cx + 14, cy + 9]])
            line("stem", [cx, cy - 12], [cx, cy - 3])
            line("handle", [cx - 6, cy - 12], [cx + 6, cy - 12])
        elif symbol == "vessel":
            b.rect("layer-parts", f"part-{oid}-symbol-body", _rect(cx - 10, cy - 14, 20, 28),
                   fill, stroke, 1.4, 6, "part_symbol", oid, evidence)
            line("liquid", [cx - 8, cy + 5], [cx + 8, cy + 5])
            line("top", [cx - 7, cy - 8], [cx + 7, cy - 8])
        elif symbol == "sensor":
            circle("body", cx, cy - 2, 11)
            line("needle", [cx, cy - 2], [cx + 6, cy - 8])
            circle("hub", cx, cy - 2, 1.8, stroke)
            line("stem", [cx, cy + 9], [cx, cy + 15])
        elif symbol == "controller":
            b.rect("layer-parts", f"part-{oid}-symbol-screen", _rect(cx - 15, cy - 12, 30, 19),
                   fill, stroke, 1.4, 2, "part_symbol", oid, evidence)
            line("stand", [cx, cy + 7], [cx, cy + 13])
            line("base", [cx - 9, cy + 13], [cx + 9, cy + 13])
            line("trace", [cx - 11, cy - 2], [cx - 5, cy - 6])
            line("trace2", [cx - 5, cy - 6], [cx + 1, cy + 1])
            line("trace3", [cx + 1, cy + 1], [cx + 11, cy - 5])
        elif symbol == "sample":
            polygon("flask", [[cx - 4, cy - 14], [cx + 4, cy - 14], [cx + 4, cy - 5],
                              [cx + 12, cy + 12], [cx - 12, cy + 12], [cx - 4, cy - 5]])
            line("liquid", [cx - 8, cy + 5], [cx + 8, cy + 5])
            line("neck", [cx - 5, cy - 14], [cx + 5, cy - 14])
        elif symbol == "waste":
            polygon("container", [[cx - 12, cy - 10], [cx + 12, cy - 10], [cx + 8, cy + 13], [cx - 8, cy + 13]])
            line("liquid", [cx - 8, cy + 5], [cx + 8, cy + 5])
            line("inlet", [cx, cy - 16], [cx, cy - 7])
        elif symbol == "filter":
            b.rect("layer-parts", f"part-{oid}-symbol-body", _rect(cx - 12, cy - 14, 24, 28),
                   fill, stroke, 1.4, 2, "part_symbol", oid, evidence)
            line("membrane", [cx - 8, cy - 10], [cx + 8, cy + 10], "3 3")
            line("membrane2", [cx - 8, cy - 2], [cx + 2, cy + 10], "3 3")
        elif symbol == "decision":
            polygon("diamond", [[cx, cy - 14], [cx + 15, cy], [cx, cy + 14], [cx - 15, cy]])
            b.text("layer-parts", f"part-{oid}-symbol-question", cx, cy - 8, ["?"], 13,
                   stroke, "middle", 600, "part_symbol", oid, evidence)
        elif symbol == "junction":
            circle("hub", cx, cy, 5, stroke)
            line("left", [cx - 16, cy], [cx - 5, cy])
            line("right", [cx + 5, cy], [cx + 16, cy])
            line("down", [cx, cy + 5], [cx, cy + 15])

    def render(self, canvas: dict[str, Any], apparatus: dict[str, float],
               steps_box: dict[str, float] | None, legend_y: float | None) -> None:
        b = self.builder
        width, height = canvas["width"], canvas["height"]
        b.rect("layer-background", "canvas-background", _rect(0, 0, width, height),
               canvas["background"], object_type="canvas", object_id="canvas")
        if apparatus is not None:
            b.rect("layer-background", "apparatus-background", apparatus, "#fbfdff", "#e2e8f0", 1, 8)
            b.text("layer-background", "apparatus-heading", apparatus["x"] + 14, apparatus["y"] + 10,
                   ["Experimental apparatus / directed process graph"], 12, "#475569", weight=600,
                   object_type="section_heading", object_id="apparatus")
        title = str(self.source.get("title") or "Scientific apparatus and technical route")
        title_lines = self.metrics.wrap(title, width - 2 * self.margin, 24)
        b.text("layer-background", "figure-title", self.margin, 22, title_lines, 24,
               "#0f172a", weight=600, object_type="figure_title", object_id="figure")
        for pipe in self.pipes:
            if not pipe["points"]:
                continue
            style = ROLE_STYLES[pipe["role"]]
            channel = pipe.get("channel") or "bulk"
            semantic_role_dash = pipe["role"] in ("recycle", "waste", "energy", "information")
            dash = style["dash"] if semantic_role_dash or channel not in CHANNEL_DASH or channel == "bulk" else CHANNEL_DASH[channel]
            pipe["line_style"] = {"color": style["color"], "dash": dash, "channel": channel}
            marker = b.marker(pipe["role"], style["color"]) if pipe["arrow"] != "none" else None
            pipe["svg_id"] = b.path(
                "layer-pipes", f"pipe-{pipe['id']}", pipe["points"], style["color"], 2.2,
                dash, marker if pipe["arrow"] == "bidirectional" else None,
                marker if pipe["arrow"] in ("forward", "bidirectional") else None,
                "pipe", pipe["id"], pipe.get("evidence_id"),
                {"data-role": pipe["role"], "data-channel": channel,
                 "data-direction-reviewed": pipe.get("direction_reviewed", "")},
            )
        for pipe in self.pipes:
            if "svg_id" not in pipe:
                pipe["svg_id"] = None

        for part in self.parts:
            kind = part["kind"].lower()
            radius = 22 if any(token in kind for token in ("vessel", "tank", "column")) else 7
            extra = {"stroke-dasharray": "6 4"} if part.get("standalone") else None
            part["svg_id"] = b.rect("layer-parts", f"part-{part['id']}", part["bounds"],
                                    "#ffffff", "#1e40af", 1.8, radius, "part", part["id"],
                                    part.get("evidence_id"), extra)
            name_lines = self._part_name_lines[part["id"]]
            name_height = len(name_lines) * self.metrics.line_height(15)
            name_top = part["y"] + 14
            b.text("layer-parts", f"part-{part['id']}-name", part["x"] + part["w"] / 2,
                   name_top, name_lines, 15, "#0f172a", "middle", 600,
                   "part_label", part["id"], part.get("evidence_id"))
            kind_lines = self.metrics.wrap(part["kind"].replace("_", " "), part["w"] - 22, 10)
            b.text("layer-parts", f"part-{part['id']}-kind", part["x"] + part["w"] / 2,
                   name_top + name_height + 4, kind_lines, 10, "#64748b", "middle", "normal",
                   "part_kind", part["id"], part.get("evidence_id"))
            self._render_part_symbol(part)
            if part.get("standalone"): 
                b.text("layer-parts", f"part-{part['id']}-standalone", part["x"] + part["w"] - 8,
                       part["y"] + 4, ["standalone"], 8.5, "#64748b", "end", "normal",
                       "part_standalone", part["id"], part.get("evidence_id"))
            for interface in part["interfaces"]:
                oid = f"{part['id']}.{interface['id']}"
                interface_evidence = interface.get("evidence_id", part.get("evidence_id"))
                interface["svg_id"] = b.circle("layer-parts", f"interface-{oid}",
                                               interface["x"], interface["y"], 3.6,
                                               "#ffffff", "#1d4ed8", "interface", oid,
                                               interface_evidence)
                if interface["side"] == "left":
                    tx, anchor, top = interface["x"] + 7, "start", interface["y"] - 15
                elif interface["side"] == "right":
                    tx, anchor, top = interface["x"] - 7, "end", interface["y"] - 15
                elif interface["side"] == "top":
                    tx, anchor, top = interface["x"] + 7, "start", interface["y"] + 5
                else:
                    tx, anchor, top = interface["x"] + 7, "start", interface["y"] - 17
                lines = self.metrics.wrap(interface["id"], max(36, min(82, part["w"] / 2)), 8.5)
                b.text("layer-labels", f"interface-label-{oid}", tx, top, lines, 8.5,
                       "#1e3a8a", anchor, "normal", "interface_label", oid,
                       interface_evidence, paint_order=True)
            if part["explicit_h"]:
                natural = name_top + name_height + 4 + len(kind_lines) * self.metrics.line_height(10)
                if natural > part["y"] + part["h"] - 5:
                    self.warnings.append(f"Part {part['id']}: labels exceed the explicitly supplied height.")
                    self._local_overflow.append({
                        "svg_id": None, "object_type": "part_label", "object_id": part["id"],
                        "reason": "labels exceed explicitly supplied part height",
                        "required_bottom": round(natural, 3),
                        "available_bottom": round(part["y"] + part["h"] - 5, 3),
                    })

        if steps_box:
            self._render_steps(steps_box)
        if self.route.get("phases"):
            self._render_route()
        if apparatus is not None:
            for pipe in self.pipes:
                self._pipe_label(pipe, apparatus)
        if legend_y is not None:
            self._render_legend(legend_y, width)

    def _render_steps(self, box: dict[str, float]) -> None:
        b = self.builder
        b.rect("layer-steps", "steps-panel", box, "#ffffff", "#cbd5e1", 1, 7,
               "steps_panel", "steps")
        b.text("layer-steps", "steps-heading", box["x"] + 14, box["y"] + 10,
               ["Numbered procedure"], 15, "#0f172a", weight=600,
               object_type="section_heading", object_id="steps")
        header_y = box["y"] + 44
        columns = self._step_draw[1]["columns"] if self.steps else {}
        x = box["x"]
        headers = (("number", "No."), ("text", "Step"), ("evidence", "Evidence"),
                   ("references", "Object references"))
        b.rect("layer-steps", "steps-header-background", _rect(x, header_y, box["width"], 34),
               "#f1f5f9", "none")
        for key, label in headers:
            width = columns[key]
            b.text("layer-steps", f"steps-header-{key}", x + 8, header_y + 8, [label], 10.5,
                   "#475569", weight=600, object_type="step_header", object_id=key)
            x += width
        for step in self.steps:
            draw = self._step_draw[step["no"]]
            row = step["layout"]
            evidence = step.get("evidence_id")
            step["svg_id"] = b.rect("layer-steps", f"step-{step['no']}", row,
                                    "#ffffff" if step["no"] % 2 else "#f8fafc", "#e2e8f0", .7,
                                    0, "step", step["no"], evidence)
            x = row["x"]
            number_box = _rect(x + 7, row["y"] + 8, 28, 28)
            b.circle("layer-steps", f"step-{step['no']}-number-circle", number_box["x"] + 14,
                     number_box["y"] + 14, 13, "#1d4ed8", "#1d4ed8", "step_number", step["no"], evidence)
            b.text("layer-steps", f"step-{step['no']}-number", number_box["x"] + 14,
                   number_box["y"] + 6, [str(step["no"])], 11, "#ffffff", "middle", 600,
                   "step_number", step["no"], evidence)
            x += draw["columns"]["number"]
            b.text("layer-steps", f"step-{step['no']}-text", x + 10, row["y"] + 10,
                   draw["step_lines"], 13, "#0f172a", object_type="step_text",
                   object_id=step["no"], evidence_id=evidence)
            x += draw["columns"]["text"]
            b.text("layer-steps", f"step-{step['no']}-evidence", x + 8, row["y"] + 12,
                   draw["evidence_lines"], 10.5, "#475569", object_type="step_evidence",
                   object_id=step["no"], evidence_id=evidence)
            x += draw["columns"]["evidence"]
            b.text("layer-steps", f"step-{step['no']}-references", x + 8, row["y"] + 12,
                   draw["reference_lines"], 10.5, "#475569", object_type="step_references",
                   object_id=step["no"], evidence_id=evidence,
                   extra={"data-part-ids": ",".join(step["part_ids"]),
                          "data-pipe-ids": ",".join(step["pipe_ids"])})

    def _render_route(self) -> None:
        b = self.builder
        panel = self._route_draw["panel"]
        b.rect("layer-route", "route-panel", panel, "#ffffff", "#cbd5e1", 1, 7,
               "route", "route")
        b.text("layer-route", "route-heading", panel["x"] + 14, panel["y"] + 10,
               ["Technical route — phase swimlane matrix"], 15, "#0f172a", weight=600,
               object_type="section_heading", object_id="route")
        route_marker = b.marker("route", "#1d4ed8")
        dependency_marker = b.marker("dependency", "#7e22ce")
        for phase in self.route["phases"]:
            layout = phase["layout"]
            header = _rect(layout["x"], layout["header_y"], layout["column_width"],
                           self.route["layout"]["header_height"])
            phase["svg_id"] = b.rect("layer-route", f"route-phase-{phase['id']}", header,
                                     "#dbeafe", "#2563eb", 1.2, 5, "phase", phase["id"],
                                     phase.get("evidence_id"))
            lines = self._route_draw["phase_lines"][phase["id"]]
            top = header["y"] + (header["height"] - len(lines) * self.metrics.line_height(14)) / 2
            b.text("layer-route", f"route-phase-{phase['id']}-name", header["x"] + header["width"] / 2,
                   top, lines, 14, "#1e3a8a", "middle", 600, "phase_name", phase["id"],
                   phase.get("evidence_id"))
        labels = {"goal": "GOAL", "methods": "METHODS", "outputs": "OUTPUTS", "milestone": "MILESTONE"}
        for row_name, row in self._route_draw["rows"].items():
            label_box = _rect(panel["x"] + 16, row["y"], self.route["layout"]["row_label_width"], row["height"])
            b.rect("layer-route", f"route-row-{row_name}", label_box, "#f1f5f9", "#cbd5e1", .8,
                   0, "route_row", row_name)
            b.text("layer-route", f"route-row-{row_name}-label", label_box["x"] + 10,
                   row["y"] + 14, self.metrics.wrap(labels[row_name], label_box["width"] - 16, 10.5),
                   10.5, "#475569", weight=600, object_type="route_row_label", object_id=row_name)
            for phase in self.route["phases"]:
                cell = row["cells"][phase["id"]]
                evidence = phase.get("evidence_id")
                b.rect("layer-route", f"route-{row_name}-{phase['id']}-cell", cell,
                       "#ffffff" if row_name in ("goal", "outputs") else "#fbfdff",
                       "#cbd5e1", .8, 0, f"route_{row_name}_cell", phase["id"], evidence)
                if row_name in ("goal", "milestone"):
                    lines = row["item_lines"][phase["id"]]
                    evidence = phase.get(f"{row_name}_evidence_id")
                    if phase[row_name]:
                        b.text("layer-route", f"route-{row_name}-{phase['id']}-text",
                               cell["x"] + 10, cell["y"] + 10, lines, 12, "#0f172a",
                               object_type=f"phase_{row_name}", object_id=phase["id"], evidence_id=evidence)
                else:
                    top = cell["y"] + 8
                    for item in phase[row_name]:
                        lines = row["item_lines"][item["id"]]
                        item["svg_id"] = b.text("layer-route", f"route-item-{item['id']}",
                                               cell["x"] + 10, top, lines, 12, "#0f172a",
                                               object_type=row_name[:-1] if row_name.endswith("s") else row_name,
                                               object_id=item["id"], evidence_id=item.get("evidence_id"))
                        item["layout"] = {"x": cell["x"] + 10, "y": top,
                                          "width": cell["width"] - 20,
                                          "height": len(lines) * self.metrics.line_height(12)}
                        top += len(lines) * self.metrics.line_height(12) + 8
        for transition in self._route_draw["transitions"]:
            evidence = transition.get("evidence_id")
            transition["svg_id"] = b.path("layer-route", f"route-{transition['id']}", transition["points"],
                                          "#1d4ed8", 1.8, marker_end=route_marker,
                                          object_type="milestone_transition", object_id=transition["id"],
                                          evidence_id=evidence)
            if transition["label"]:
                a, z = transition["points"]
                x = (a[0] + z[0]) / 2
                row = self._route_draw["rows"]["milestone"]
                b.text("layer-route", f"route-{transition['id']}-label", x, row["y"] + 7,
                       transition["lines"], 10.5, "#1e3a8a", "middle", 600,
                       "milestone", transition["id"], evidence, paint_order=True)
        for draw in self._route_draw["dependencies"]:
            dep = draw["dependency"]
            dep["svg_id"] = b.path("layer-route", f"route-{dep['id']}", dep["points"],
                                   "#7e22ce", 1.5, "5 4", marker_end=dependency_marker,
                                   object_type="route_dependency", object_id=dep["id"],
                                   evidence_id=dep.get("evidence_id"))
            if dep["label"]:
                b.text("layer-route", f"route-{dep['id']}-label", draw["label_x"], draw["label_y"],
                       draw["lines"], 10.5, "#6b21a8", "middle", "normal",
                       "route_dependency_label", dep["id"], dep.get("evidence_id"), paint_order=True)

    def _legend_entries(self) -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []
        used: set[tuple[str, str]] = set()
        for pipe in self.pipes:
            if not pipe.get("points"):
                continue
            key = (pipe["role"], pipe.get("channel") or "bulk")
            if key in used:
                continue
            used.add(key)
            style = ROLE_STYLES[pipe["role"]]
            label = style["label"] + (f" · {key[1]}" if key[1] != "bulk" else "")
            entries.append({"kind": "role", "role": pipe["role"], "channel": key[1], "label": label})
        if any(not interface.get("implicit") for part in self.parts for interface in part["interfaces"]):
            entries.append({"kind": "interface", "label": "Explicit interface"})
        symbols = list(dict.fromkeys(part["symbol"] for part in self.parts if part.get("symbol") != "unit"))
        if symbols:
            entries.append({"kind": "symbols", "label": "Pictograms: " + ", ".join(symbols)})
        return entries

    def _render_legend(self, y: float, width: float) -> None:
        entries = self._legend_entries()
        columns = 3 if width >= 850 else 2
        rows = math.ceil(len(entries) / columns)
        box = _rect(self.margin, y, width - 2 * self.margin, 44 + rows * 30)
        self._legend_box = box
        b = self.builder
        b.rect("layer-legend", "legend-panel", box, "#ffffff", "#cbd5e1", 1, 7,
               "legend", "legend")
        b.text("layer-legend", "legend-heading", box["x"] + 14, box["y"] + 10,
               ["Legend — only encodings present in this figure"], 12, "#334155", weight=600,
               object_type="legend_heading", object_id="legend")
        cell_width = box["width"] / columns
        for index, entry in enumerate(entries):
            column, row = index % columns, index // columns
            x = box["x"] + 16 + column * cell_width
            cy = box["y"] + 42 + row * 30
            object_id = f"{entry.get('role', entry['kind'])}-{entry.get('channel', '')}".strip("-")
            if entry["kind"] == "role":
                style = ROLE_STYLES[entry["role"]]
                channel = entry["channel"]
                semantic_role_dash = entry["role"] in ("recycle", "waste", "energy", "information")
                dash = style["dash"] if semantic_role_dash or channel not in CHANNEL_DASH or channel == "bulk" else CHANNEL_DASH[channel]
                b.path("layer-legend", f"legend-{object_id}-line", [[x, cy], [x + 52, cy]],
                       style["color"], 2.2, dash, marker_end=b.marker(entry["role"], style["color"]),
                       object_type="legend_role", object_id=object_id)
            elif entry["kind"] == "interface":
                b.circle("layer-legend", "legend-interface-symbol", x + 25, cy, 3.6,
                         "#ffffff", "#1d4ed8", "legend_interface", "interface", None)
            else:
                b.rect("layer-legend", "legend-symbol-key", _rect(x + 8, cy - 8, 34, 16),
                       "#eff6ff", "#1e40af", 1.2, 3, "legend_symbols", "symbols")
            b.text("layer-legend", f"legend-{object_id}-label", x + 62, cy - 8,
                   self.metrics.wrap(entry["label"], max(80, cell_width - 78), 10.5), 10.5,
                   "#334155", object_type="legend_label", object_id=object_id)

    def steps_markdown(self) -> str:
        lines = ["# Steps", ""]
        if not self.steps:
            lines.append("No steps supplied.")
        for step in self.steps:
            lines.append(f"{step['no']}. {step['text']}")
            if step.get("evidence_id") is not None:
                lines.append(f"   - Evidence: `{step['evidence_id']}`")
            if step["part_ids"]:
                lines.append("   - Parts: " + ", ".join(f"`{value}`" for value in step["part_ids"]))
            if step["pipe_ids"]:
                lines.append("   - Pipes: " + ", ".join(f"`{value}`" for value in step["pipe_ids"]))
        return "\n".join(lines) + "\n"

    def run(self) -> dict[str, Any]:
        self.normalize_shells()
        self.compute_ranks()
        # Dimensions and rank widths determine the final horizontal canvas first.
        self._prepare_dimensions()
        provisional_width = self._initial_width()
        title = str(self.source.get("title") or "Scientific apparatus and technical route")
        title_lines = self.metrics.wrap(title, provisional_width - 2 * self.margin, 24)
        title_height = len(title_lines) * self.metrics.line_height(24)
        apparatus_y = 22 + title_height + 22
        content_top = apparatus_y + 44
        width = self.layout_parts(content_top)
        # If automatic collision avoidance widened the figure, title wrapping is recomputed.
        if width != provisional_width:
            title_lines = self.metrics.wrap(title, width - 2 * self.margin, 24)
            title_height = len(title_lines) * self.metrics.line_height(24)
            new_apparatus_y = 22 + title_height + 22
            delta = new_apparatus_y - apparatus_y
            if abs(delta) > 1e-6:
                # Only automatic y positions can be translated; explicit y is inviolable.
                for part in self.parts:
                    if part.get("y") is None or not part["layout"]["explicit_y"]:
                        part["y"] += delta
                        part["bounds"]["y"] = part["y"]
                apparatus_y = new_apparatus_y
        self.position_interfaces()
        self.resolve_endpoints()
        max_part_bottom = max((_bottom(part["bounds"]) for part in self.parts), default=content_top)
        has_apparatus = bool(self.parts or self.pipes)
        apparatus = (_rect(self.margin, apparatus_y, width - 2 * self.margin,
                           max(230, max_part_bottom - apparatus_y + 116)) if has_apparatus else None)
        if apparatus is not None:
            # Routing is restricted to the apparatus band, never through later panels.
            routing_bounds = _rect(max(8, apparatus["x"] - 22), apparatus["y"] + 4,
                                   apparatus["width"] + 44, apparatus["height"] - 12)
            if _right(routing_bounds) > width - 4:
                routing_bounds["width"] = width - 4 - routing_bounds["x"]
            self.route_pipes(routing_bounds)
            cursor = _bottom(apparatus) + 26
        else:
            cursor = apparatus_y
        steps_box = None
        if self.steps:
            steps_bottom = self.layout_steps(cursor, width)
            steps_box = self._step_draw["panel"]
            cursor = steps_bottom + 26
        route_bottom = self.layout_route(cursor, width)
        legend_entries = self._legend_entries()
        if legend_entries:
            legend_y = route_bottom + 20
            legend_rows = math.ceil(len(legend_entries) / (3 if width >= 850 else 2))
            content_bottom = legend_y + 44 + legend_rows * 30
        else:
            legend_y = None
            content_bottom = route_bottom
        source_canvas = self.source.get("canvas") or {}
        height = max(_positive(source_canvas.get("height"), 0, 0), content_bottom + self.margin)
        canvas = {"width": round(width, 3), "height": round(height, 3),
                  "background": str(source_canvas.get("background") or "#ffffff")}
        self.render(canvas, apparatus, steps_box, legend_y)

        svg_text = self.builder.render(width, height, canvas["background"])
        svg_sha256 = hashlib.sha256(svg_text.encode("utf-8")).hexdigest()
        overflow = list(self._local_overflow)
        for element_id, box in self.builder.bounds.items():
            if (box["x"] < -0.01 or box["y"] < -0.01 or
                    _right(box) > width + 0.01 or _bottom(box) > height + 0.01):
                mapped = self.builder.element_map[element_id]
                overflow.append({"svg_id": element_id, "object_type": mapped["object_type"],
                                 "object_id": mapped["object_id"], "bounds": box,
                                 "reason": "element extends beyond canvas"})
        content_bounds = _union(box for element_id, box in self.builder.bounds.items()
                                if element_id not in ("canvas-background",))
        sections = {"apparatus": apparatus, "steps": steps_box,
                    "route": self.route.get("layout"), "legend": getattr(self, "_legend_box", None)}
        counts = {
            "parts": len(self.parts),
            "interfaces": sum(len(part["interfaces"]) for part in self.parts),
            "pipes": len(self.pipes),
            "pipes_routed": sum(1 for pipe in self.pipes if pipe["points"]),
            "pipes_failed": sum(1 for pipe in self.pipes if not pipe["points"]),
            "steps": len(self.steps),
            "phases": len(self.route.get("phases") or []),
            "route_dependencies": len(self.route.get("dependencies") or []),
            "legend_entries": len(legend_entries),
            "native_part_symbols": sum(1 for part in self.parts if part.get("symbol") != "unit"),
            "svg_elements": len(self.builder.element_map),
        }
        record = {
            "canvas": canvas,
            "bounds": {"content": content_bounds, "sections": sections},
            "font": self.metrics.record(),
            "counts": counts,
            "routing_failures": self.routing_failures,
            "routing_attempts": getattr(self, "routing_attempts", []),
            "route_failures": self.route_failures,
            "overflow": overflow,
            "warnings": list(dict.fromkeys(self.warnings)),
            "svg_sha256": svg_sha256,
        }
        result = copy.deepcopy(self.source)
        result["title"] = title
        result["canvas"] = canvas
        result["parts"] = self.parts
        result["pipes"] = self.pipes
        result["steps"] = self.steps
        result["route"] = self.route
        result["layout"] = {"sections": sections, "title_lines": title_lines,
                            "router": {"grid": 10, "algorithm": "orthogonal A*",
                                       "recycle_edges_excluded_from_ranking": True}}
        result["render_record"] = record

        self.out_dir.mkdir(parents=True, exist_ok=True)
        _write_text(self.out_dir / "figure.svg", svg_text)
        _write_json(self.out_dir / "parts.json", self.parts)
        _write_json(self.out_dir / "pipes.json", self.pipes)
        _write_json(self.out_dir / "steps.json", self.steps)
        _write_text(self.out_dir / "steps.md", self.steps_markdown())
        _write_json(self.out_dir / "route.json", self.route)
        _write_json(self.out_dir / "element_map.json", self.builder.element_map)
        _write_json(self.out_dir / "render_record.json", record)
        return result


def render_figure(graph: dict, out_dir: Path, font: dict, style: dict) -> dict:
    """Normalize, route, render and serialize one apparatus/route figure.

    The returned dictionary is the normalized graph.  In particular, part and
    interface coordinates are absolute, pipe points are normalized absolute
    orthogonal polylines, step numbers are continuous from one, and route.layout
    describes the swimlane matrix.  Failed pipes always have ``points == []``
    and a corresponding entry in render_record.routing_failures.
    """
    return Renderer(graph, Path(out_dir), font or {}, style or {}).run()


__all__ = ["render_figure"]
