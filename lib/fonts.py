"""Font discovery with explicit substitution and glyph-coverage reporting."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Any


def _run(command: list[str]) -> str:
    try:
        completed = subprocess.run(command, capture_output=True, text=True, timeout=20, check=False)
        return completed.stdout if completed.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def check_coverage(font: dict, texts: list[str]) -> dict:
    """Check the actual non-ASCII characters required by the supplied texts."""
    required = sorted({character for text in (texts or []) for character in str(text) if ord(character) > 127})
    if not required:
        return {
            "result": "pass",
            "missing_characters": [],
            "checked_characters": [],
            "detail": "All supplied text is ASCII; no non-ASCII font coverage is required.",
        }

    font = font if isinstance(font, dict) else {}
    path_value = font.get("path")
    if not path_value:
        return {
            "result": "fail",
            "missing_characters": required,
            "checked_characters": required,
            "detail": "Required non-ASCII characters are present but no font file path was supplied.",
        }
    path = Path(str(path_value))
    if not path.is_file():
        return {
            "result": "fail",
            "missing_characters": required,
            "checked_characters": required,
            "detail": f"Required non-ASCII characters cannot be covered because the font file was not found: {path}",
        }

    try:
        from fontTools.ttLib import TTFont  # type: ignore
    except ImportError:
        return {
            "result": "not_checked",
            "missing_characters": [],
            "checked_characters": required,
            "detail": "fontTools is unavailable; non-ASCII glyph coverage was not checked.",
        }

    index_value = None
    for key in ("fontNumber", "font_number", "ttc_index", "index"):
        if font.get(key) is not None:
            index_value = font[key]
            break
    if index_value is None and path.suffix.lower() in {".ttc", ".otc"}:
        index_value = 0
    options: dict[str, Any] = {}
    if index_value is not None:
        if isinstance(index_value, bool):
            return {
                "result": "fail",
                "missing_characters": required,
                "checked_characters": required,
                "detail": "The font collection index must be a non-negative integer.",
            }
        try:
            index = int(index_value)
        except (TypeError, ValueError):
            return {
                "result": "fail",
                "missing_characters": required,
                "checked_characters": required,
                "detail": f"Invalid font collection index: {index_value}",
            }
        if index < 0 or str(index_value).strip() != str(index):
            return {
                "result": "fail",
                "missing_characters": required,
                "checked_characters": required,
                "detail": f"Invalid font collection index: {index_value}",
            }
        options["fontNumber"] = index

    try:
        ttfont = TTFont(str(path), lazy=True, **options)
        try:
            cmap = ttfont.getBestCmap() or {}
            missing = [
                character
                for character in required
                if ord(character) not in cmap or cmap[ord(character)] in (None, "", ".notdef")
            ]
        finally:
            ttfont.close()
    except Exception as exc:
        return {
            "result": "fail",
            "missing_characters": required,
            "checked_characters": required,
            "detail": f"Font coverage check failed for {path}: {exc}",
        }

    return {
        "result": "fail" if missing else "pass",
        "missing_characters": missing,
        "checked_characters": required,
        "detail": (
            f"Font is missing {len(missing)} required non-ASCII character(s): {''.join(missing)}"
            if missing
            else f"All {len(required)} required non-ASCII character(s) are covered by the font cmap."
        ),
    }


def discover_font(preferred: str | None = None) -> dict[str, Any]:
    notes: list[str] = []
    requested = preferred or os.environ.get("FIGURE_FONT") or ""
    candidates: list[tuple[str, str]] = []
    if requested:
        requested_path = Path(requested)
        if requested_path.is_file():
            return {
                "family": requested_path.stem,
                "path": str(requested_path),
                "requested": requested,
                "substituted": False,
                "cjk": False,
                "notes": [
                    "Using the explicitly supplied font file.",
                    "CJK capability is not inferred from the file; use check_coverage with the actual labels.",
                ],
            }
        if shutil.which("fc-match"):
            match = _run(["fc-match", "-f", "%{file}\n%{family}\n", requested]).splitlines()
            if len(match) >= 2 and Path(match[0]).is_file():
                candidates.append((match[1].split(",")[0], match[0]))
        if not candidates:
            notes.append(f"Requested font '{requested}' was not resolved; an available fallback was selected.")

    if shutil.which("fc-list"):
        output = _run(["fc-list", ":lang=zh", "file", "family"])
        for line in output.splitlines():
            if ":" in line:
                path, family = line.split(":", 1)
                path = path.strip()
                if Path(path).is_file():
                    candidates.append((family.strip().split(",")[0], path))
        if not candidates:
            output = _run(["fc-list", "file", "family"])
            for line in output.splitlines():
                if ":" in line:
                    path, family = line.split(":", 1)
                    if Path(path.strip()).is_file():
                        candidates.append((family.strip().split(",")[0], path.strip()))

    windows_fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    for filename, family in (
        ("msyh.ttc", "Microsoft YaHei"),
        ("simhei.ttf", "SimHei"),
        ("simsun.ttc", "SimSun"),
        ("DejaVuSans.ttf", "DejaVu Sans"),
    ):
        path = windows_fonts / filename
        if path.is_file():
            candidates.append((family, str(path)))
    for root in (Path("/usr/share/fonts"), Path("/usr/local/share/fonts")):
        if root.is_dir():
            for pattern in ("*NotoSansCJK*", "*SourceHanSans*", "*wqy*", "*DejaVuSans.ttf"):
                for path in sorted(root.rglob(pattern))[:4]:
                    candidates.append((path.stem, str(path)))

    unique: list[tuple[str, str]] = []
    seen: set[str] = set()
    for family, path in candidates:
        if path not in seen:
            unique.append((family, path))
            seen.add(path)
    if not unique:
        return {
            "family": "sans-serif",
            "path": None,
            "requested": requested,
            "substituted": bool(requested),
            "cjk": False,
            "notes": notes + ["No font file was discovered; SVG uses the generic sans-serif family."],
        }
    preferred_order = ("Noto Sans CJK", "Source Han Sans", "Microsoft YaHei", "WenQuanYi", "SimHei", "DejaVu Sans")
    family, path = unique[0]
    for wanted in preferred_order:
        match = next(((f, p) for f, p in unique if wanted.lower() in f.lower() or wanted.lower().replace(" ", "") in p.lower()), None)
        if match:
            family, path = match
            break
    cjk = any(token in (family + path).lower() for token in ("cjk", "sourcehan", "yahei", "simhei", "simsun", "wqy", "noto"))
    if not cjk:
        notes.append("The selected font is not confirmed for CJK; English labels are required unless glyph coverage is checked.")
    return {
        "family": family or Path(path).stem,
        "path": path,
        "requested": requested,
        "substituted": bool(requested and requested not in (family, path)),
        "cjk": cjk,
        "notes": notes,
    }
