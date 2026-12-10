"""Runtime inventory, written before any rendering work."""
from __future__ import annotations

import importlib.util
import json
import platform
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

MODULES = ("yaml", "PIL", "fontTools", "cairosvg", "fitz", "pymupdf", "matplotlib", "lxml")
COMMANDS = ("pdftotext", "pdftoppm", "pdfinfo", "pdffonts", "rsvg-convert", "libreoffice", "soffice", "fc-list", "fc-match")


def _module_status(name: str) -> bool | str:
    try:
        return bool(importlib.util.find_spec(name))
    except Exception as exc:
        return f"probe_failed: {type(exc).__name__}"


def probe_environment(out_dir: str | Path) -> dict[str, Any]:
    report: dict[str, Any] = {
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "libraries": {name: _module_status(name) for name in MODULES},
        "commands": {name: shutil.which(name) for name in COMMANDS},
        "cjk_fonts": [],
    }
    fc_list = shutil.which("fc-list")
    if fc_list:
        try:
            completed = subprocess.run([fc_list, ":lang=zh", "file", "family"], capture_output=True,
                                       text=True, timeout=20, check=False)
            report["cjk_fonts"] = [line for line in completed.stdout.splitlines() if line.strip()][:40]
            report["cjk_font_count_reported"] = len([line for line in completed.stdout.splitlines() if line.strip()])
        except (OSError, subprocess.SubprocessError) as exc:
            report["font_probe_error"] = str(exc)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "probe.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return report
