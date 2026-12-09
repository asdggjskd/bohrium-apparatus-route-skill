"""Deterministic SVG text measurement and wrapping.

Pillow is used when a usable font file is supplied.  The fallback deliberately
uses only Unicode/code-point properties so layout is reproducible without any
installed fonts or third-party packages.
"""
from __future__ import annotations

import math
import re
import unicodedata
from pathlib import Path
from typing import Any, Iterable

try:  # Pillow is optional.
    from PIL import ImageFont  # type: ignore
except Exception:  # ImportError and broken Pillow installations are equivalent here.
    ImageFont = None  # type: ignore


_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9_+./%:@#-]*|[ \t]+|.", re.DOTALL)


def _number(value: Any, default: float) -> float:
    try:
        result = float(value)
        return result if math.isfinite(result) else default
    except (TypeError, ValueError):
        return default


class TextMetrics:
    """Measure and wrap text without embedding a font or using external assets."""

    def __init__(self, font: dict[str, Any] | None = None) -> None:
        self.font = dict(font or {})
        self.family = str(self.font.get("family") or "sans-serif")
        self.path = self.font.get("path")
        self._fonts: dict[int, Any] = {}
        self._cache: dict[tuple[str, int], float] = {}
        self.notes: list[str] = list(self.font.get("notes") or [])
        self.mode = "approximate"
        self.error: str | None = None
        path = Path(str(self.path)) if self.path else None
        if path is None:
            self.notes.append("No font.path supplied; deterministic approximate metrics used.")
        elif not path.is_file():
            self.error = "font.path is not a readable file"
            self.notes.append(self.error + "; deterministic approximate metrics used.")
        elif ImageFont is None:
            self.error = "Pillow is unavailable"
            self.notes.append(self.error + "; deterministic approximate metrics used.")
        else:
            try:
                # Loading once here validates the file.  Instances are cached by size.
                self._load_font(14)
                self.mode = "pil"
                self.notes.append("Text measured with Pillow and the supplied font file.")
            except Exception as exc:
                self.error = f"Cannot load font: {exc}"
                self._fonts.clear()
                self.notes.append(self.error + "; deterministic approximate metrics used.")

    def _load_font(self, size: int) -> Any:
        size = max(1, int(size))
        if size not in self._fonts:
            kwargs: dict[str, Any] = {}
            index = self.font.get("index", self.font.get("collection_index"))
            if index is not None:
                try:
                    kwargs["index"] = int(index)
                except (TypeError, ValueError):
                    pass
            self._fonts[size] = ImageFont.truetype(str(self.path), size=size, **kwargs)
        return self._fonts[size]

    @staticmethod
    def _approx_char_width(char: str) -> float:
        if char in "\t":
            return 1.32
        if char.isspace():
            return 0.33
        if unicodedata.east_asian_width(char) in ("W", "F"):
            return 1.0
        category = unicodedata.category(char)
        if category.startswith("M"):
            return 0.0
        if char in "ilI.,'`|!:;":
            return 0.30
        if char in "mwMW@":
            return 0.88
        if char.isupper():
            return 0.64
        return 0.55

    def width(self, text: Any, size: float = 14) -> float:
        """Return the width of one line in SVG user units."""
        value = "" if text is None else str(text)
        pixel_size = max(1, int(round(_number(size, 14))))
        key = (value, pixel_size)
        if key in self._cache:
            return self._cache[key]
        if self.mode == "pil":
            try:
                result = float(self._load_font(pixel_size).getlength(value))
            except Exception:
                result = sum(self._approx_char_width(c) for c in value) * pixel_size
        else:
            result = sum(self._approx_char_width(c) for c in value) * pixel_size
        self._cache[key] = result
        return result

    @staticmethod
    def line_height(size: float = 14) -> float:
        return max(1.0, _number(size, 14) * 1.32)

    def _split_long_token(self, token: str, max_width: float, size: float) -> list[str]:
        pieces: list[str] = []
        current = ""
        for char in token:
            candidate = current + char
            if current and self.width(candidate, size) > max_width:
                pieces.append(current)
                current = char
            else:
                current = candidate
        if current or not pieces:
            pieces.append(current)
        return pieces

    def wrap(self, text: Any, max_width: float, size: float = 14,
             max_lines: int | None = None) -> list[str]:
        """Wrap Latin words and CJK characters, retaining explicit newlines.

        Long tokens are split by code point.  No lines are silently discarded:
        when max_lines is reached, remaining text is retained on the final line
        and ellipsized only if it physically cannot fit.
        """
        value = "" if text is None else str(text)
        limit = max(1.0, _number(max_width, 1.0))
        paragraphs = value.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        lines: list[str] = []
        for paragraph in paragraphs:
            if paragraph == "":
                lines.append("")
                continue
            current = ""
            for match in _WORD.finditer(paragraph):
                token = match.group(0)
                if token.isspace():
                    if not current:
                        continue
                    token = " "
                candidate = current + token
                if current and self.width(candidate.rstrip(), size) <= limit:
                    current = candidate
                    continue
                if not current and self.width(token.strip(), size) <= limit:
                    current = token.strip() if token.isspace() else token
                    continue
                if current.strip():
                    lines.append(current.rstrip())
                    current = ""
                token = token.lstrip()
                if not token:
                    continue
                if self.width(token, size) <= limit:
                    current = token
                else:
                    pieces = self._split_long_token(token, limit, size)
                    lines.extend(pieces[:-1])
                    current = pieces[-1]
            if current.strip() or not lines:
                lines.append(current.rstrip())
        if not lines:
            lines = [""]
        if max_lines is not None and max_lines > 0 and len(lines) > max_lines:
            remaining = lines[max_lines - 1:]
            lines = lines[:max_lines - 1] + [" ".join(x for x in remaining if x)]
            last = lines[-1]
            while last and self.width(last + "…", size) > limit:
                last = last[:-1]
            lines[-1] = (last.rstrip() + "…") if last else "…"
        return lines

    def block_size(self, lines: Iterable[str], size: float = 14) -> tuple[float, float]:
        values = list(lines)
        return (
            max((self.width(line, size) for line in values), default=0.0),
            len(values) * self.line_height(size),
        )

    def record(self) -> dict[str, Any]:
        """Serializable font/provenance information for render_record.json."""
        return {
            "family": self.family,
            "path": str(self.path) if self.path else None,
            "measurement": self.mode,
            "error": self.error,
            "notes": list(dict.fromkeys(str(note) for note in self.notes)),
        }
