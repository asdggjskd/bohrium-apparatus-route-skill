"""Inventory source files without following symbolic links.

The only required dependency is the Python standard library.  PyMuPDF
(``fitz``) and Pillow are used opportunistically when already installed.
"""

from __future__ import annotations

import csv
import hashlib
import importlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import time
import xml.etree.ElementTree as ET
from collections import Counter
from typing import Callable

_MAX_HASH_BYTES = 64 * 1024 * 1024
_METADATA_BUDGET_SECONDS = 8.0


class _Budget:
    """Wall-clock guard so inventory cannot consume the per-case execution budget."""

    def __init__(self, seconds: float = _METADATA_BUDGET_SECONDS):
        self.deadline = time.monotonic() + seconds
        self.exhausted = False

    def has_time(self) -> bool:
        if time.monotonic() >= self.deadline:
            self.exhausted = True
            return False
        return True


_TEXT_SUFFIXES = {
    ".cfg",
    ".css",
    ".csv",
    ".htm",
    ".html",
    ".ini",
    ".js",
    ".json",
    ".jsonl",
    ".markdown",
    ".md",
    ".mjs",
    ".ndjson",
    ".ps1",
    ".py",
    ".rst",
    ".sh",
    ".sql",
    ".svg",
    ".tex",
    ".toml",
    ".ts",
    ".tsv",
    ".txt",
    ".xml",
    ".yaml",
    ".yml",
}
_RASTER_SUFFIXES = {
    ".bmp",
    ".gif",
    ".ico",
    ".jpeg",
    ".jpg",
    ".png",
    ".tif",
    ".tiff",
    ".webp",
}
_INKSCAPE_GROUPMODE = "{http://www.inkscape.org/namespaces/inkscape}groupmode"


class _RejectingTreeBuilder(ET.TreeBuilder):
    """Retain XML comments/PIs tolerance but reject DTDs and entities."""

    def doctype(self, name: str, pubid: str | None, system: str | None) -> None:
        del name, pubid, system
        raise ValueError("DTD and entity declarations are not allowed")


def _xml_parser() -> ET.XMLParser:
    return ET.XMLParser(target=_RejectingTreeBuilder())


def _local_name(tag: object) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1]


def _is_within(path: Path, directory: Path) -> bool:
    try:
        path.relative_to(directory)
        return True
    except ValueError:
        return False


def _path_key(path: Path) -> str:
    return os.path.normcase(os.path.normpath(str(path)))


def _exception_text(exc: Exception) -> str:
    text = str(exc).strip()
    return f"{type(exc).__name__}: {text}" if text else type(exc).__name__


def _try_metadata(
    record: dict,
    label: str,
    function: Callable[[Path, dict], None],
    path: Path,
) -> None:
    try:
        function(path, record)
    except Exception as exc:
        record["warnings"].append(f"{label}: {_exception_text(exc)}")


def _text_metadata(path: Path, record: dict) -> None:
    with path.open("r", encoding="utf-8-sig", errors="strict", newline=None) as handle:
        record["line_count"] = sum(1 for _ in handle)


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"non-standard JSON constant {value!r}")


def _json_type(value: object) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, dict):
        return "object"
    if isinstance(value, list):
        return "array"
    if isinstance(value, str):
        return "string"
    if isinstance(value, (int, float)):
        return "number"
    return "unknown"


def _json_metadata(path: Path, record: dict) -> None:
    try:
        with path.open("r", encoding="utf-8-sig", errors="strict") as handle:
            value = json.load(handle, parse_constant=_reject_json_constant)
    except (ValueError, UnicodeError) as exc:
        record["json_valid"] = False
        record["json_top_level_type"] = None
        record["warnings"].append(f"JSON metadata: {_exception_text(exc)}")
        return
    record["json_valid"] = True
    record["json_top_level_type"] = _json_type(value)


def _csv_metadata(delimiter: str) -> Callable[[Path, dict], None]:
    def read_table(path: Path, record: dict) -> None:
        row_count = 0
        column_count = 0
        with path.open(
            "r", encoding="utf-8-sig", errors="strict", newline=""
        ) as handle:
            for row in csv.reader(handle, delimiter=delimiter):
                row_count += 1
                column_count = max(column_count, len(row))
        record["row_count"] = row_count
        record["column_count"] = column_count

    return read_table


def _svg_metadata(path: Path, record: dict) -> None:
    with path.open("rb") as handle:
        tree = ET.parse(handle, parser=_xml_parser())
    root = tree.getroot()
    if _local_name(root.tag) != "svg":
        raise ValueError(f"XML root is {_local_name(root.tag)!r}, not 'svg'")

    identifiers: set[str] = set()
    layer_count = 0
    for element in root.iter():
        identifier = element.get("id")
        if identifier and identifier.strip():
            identifiers.add(identifier.strip())
        if (
            _local_name(element.tag) == "g"
            and element.get(_INKSCAPE_GROUPMODE) == "layer"
        ):
            layer_count += 1

    record["svg_view_box"] = root.get("viewBox")
    record["svg_layer_count"] = layer_count
    record["svg_unique_id_count"] = len(identifiers)


def _pdf_metadata(path: Path, record: dict) -> None:
    errors: list[str] = []
    executable = shutil.which("pdfinfo")
    if executable:
        try:
            completed = subprocess.run(
                [executable, str(path)],
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
                check=False,
            )
            if completed.returncode == 0:
                match = re.search(r"(?m)^Pages:\s+(\d+)\s*$", completed.stdout)
                if match:
                    record["pdf_page_count"] = int(match.group(1))
                    return
                errors.append("pdfinfo output did not contain a Pages field")
            else:
                detail = completed.stderr.strip().replace("\n", " ")[:240]
                errors.append(
                    f"pdfinfo exited {completed.returncode}"
                    + (f": {detail}" if detail else "")
                )
        except Exception as exc:
            errors.append(f"pdfinfo failed: {_exception_text(exc)}")

    try:
        fitz = importlib.import_module("fitz")
    except ImportError:
        fitz = None
    except Exception as exc:
        fitz = None
        errors.append(f"fitz import failed: {_exception_text(exc)}")

    if fitz is not None:
        try:
            document = fitz.open(str(path))
            try:
                page_count = int(document.page_count)
            finally:
                document.close()
            record["pdf_page_count"] = page_count
            return
        except Exception as exc:
            errors.append(f"fitz failed: {_exception_text(exc)}")

    if errors:
        record["warnings"].append("PDF metadata: " + "; ".join(errors))


def _raster_metadata(path: Path, record: dict) -> None:
    try:
        image_module = importlib.import_module("PIL.Image")
    except ImportError:
        return

    with image_module.open(str(path)) as image:
        width, height = (int(value) for value in image.size)
        image_format = image.format
    record["width"] = width
    record["height"] = height
    record["raster_format"] = image_format


def _walk_files(root: Path, output_root: Path, warnings: list[str]) -> list[Path]:
    """Walk real directories and return deduplicated, resolved regular files."""

    files: dict[str, Path] = {}
    seen_directories: set[str] = set()
    pending = [root]

    while pending:
        directory = pending.pop()
        directory_key = _path_key(directory)
        if directory_key in seen_directories:
            continue
        seen_directories.add(directory_key)

        try:
            with os.scandir(directory) as scan:
                entries = sorted(scan, key=lambda entry: entry.name)
        except OSError as exc:
            warnings.append(f"Directory {directory}: {_exception_text(exc)}")
            continue

        for entry in entries:
            try:
                if entry.is_symlink():
                    continue
                entry_path = Path(entry.path)
                if entry.is_dir(follow_symlinks=False):
                    resolved = entry_path.resolve(strict=False)
                    if not _is_within(resolved, output_root):
                        pending.append(resolved)
                elif entry.is_file(follow_symlinks=False):
                    resolved = entry_path.resolve(strict=False)
                    if _is_within(resolved, output_root):
                        continue
                    key = _path_key(resolved)
                    if key not in files:
                        files[key] = resolved
            except OSError as exc:
                warnings.append(f"Entry {entry.path}: {_exception_text(exc)}")

    return sorted(files.values(), key=lambda path: _path_key(path))


def _file_record(path: Path, budget: "_Budget") -> dict:
    record = {
        "path": str(path),
        "suffix": path.suffix.lower(),
        "bytes": None,
        "sha256": None,
        "metadata_status": "ok",
        "warnings": [],
    }

    try:
        file_stat = path.stat(follow_symlinks=False)
        if not stat.S_ISREG(file_stat.st_mode):
            raise OSError("not a regular file")
        record["bytes"] = int(file_stat.st_size)
    except Exception as exc:
        record["warnings"].append(f"Stat: {_exception_text(exc)}")

    size = record["bytes"]
    if size is not None and size > _MAX_HASH_BYTES:
        record["metadata_status"] = "skipped_large_file"
        record["warnings"].append(
            f"SHA-256 and type metadata skipped for a file larger than {_MAX_HASH_BYTES} bytes; read only the relevant pages or rows."
        )
        return record

    try:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            while True:
                block = handle.read(1024 * 1024)
                if not block:
                    break
                digest.update(block)
        record["sha256"] = digest.hexdigest()
    except Exception as exc:
        record["warnings"].append(f"SHA-256: {_exception_text(exc)}")

    suffix = record["suffix"]
    if not budget.has_time():
        record["metadata_status"] = "skipped_time_budget"
        return record
    if suffix in _TEXT_SUFFIXES:
        _try_metadata(record, "Text metadata", _text_metadata, path)
    if suffix == ".json":
        _try_metadata(record, "JSON metadata", _json_metadata, path)
    if suffix in {".csv", ".tsv"}:
        delimiter = "\t" if suffix == ".tsv" else ","
        _try_metadata(record, "Table metadata", _csv_metadata(delimiter), path)
    if suffix == ".svg":
        _try_metadata(record, "SVG metadata", _svg_metadata, path)
    if suffix == ".pdf":
        _try_metadata(record, "PDF metadata", _pdf_metadata, path)
    if suffix in _RASTER_SUFFIXES:
        _try_metadata(record, "Raster metadata", _raster_metadata, path)

    return record


def _write_json(path: Path, payload: dict) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write("\n")


def inventory_sources(base_dir: str | Path, out_dir: str | Path) -> dict:
    """Inventory files and write ``source_inventory.json`` under *out_dir*.

    ``/input`` is preferred when it is a real directory; otherwise *base_dir*
    is used.  Symbolic links and non-regular files are skipped.  The resolved
    output directory is excluded wherever it appears under the source root.
    File-specific failures are retained in that file's ``warnings`` list.
    """

    input_root = Path("/input")
    try:
        use_input = stat.S_ISDIR(input_root.lstat().st_mode)
    except OSError:
        use_input = False

    selected_root = input_root if use_input else Path(base_dir)
    output_root = Path(out_dir).resolve(strict=False)
    warnings: list[str] = []

    try:
        root_stat = selected_root.lstat()
        if not stat.S_ISDIR(root_stat.st_mode):
            raise NotADirectoryError(
                f"source is not a real directory (symbolic links are skipped): "
                f"{selected_root}"
            )
        source_root = selected_root.resolve(strict=True)
    except (OSError, ValueError) as exc:
        source_root = Path(os.path.abspath(os.fspath(selected_root)))
        warnings.append(f"Source {selected_root}: {_exception_text(exc)}")
        paths: list[Path] = []
    else:
        paths = _walk_files(source_root, output_root, warnings)

    truncated = False
    if len(paths) > 500:
        paths = paths[:500]
        truncated = True
        warnings.append("Source inventory truncated to the first 500 sorted files; read the remaining relevant sources directly.")
    budget = _Budget()
    records = [_file_record(path, budget) for path in paths]
    if budget.exhausted:
        warnings.append("Type-metadata enrichment stopped at its time budget; SHA-256 and byte sizes are still recorded where computed.")
    suffix_counts = Counter(record["suffix"] for record in records)
    warning_count = len(warnings) + sum(
        len(record["warnings"]) for record in records
    )
    result = {
        "source_root": str(source_root),
        "truncated": truncated,
        "files": records,
        "warnings": warnings,
        "summary": {
            "file_count": len(records),
            "total_bytes": sum(
                record["bytes"] for record in records if record["bytes"] is not None
            ),
            "sha256_count": sum(
                record["sha256"] is not None for record in records
            ),
            "warning_count": warning_count,
            "suffix_counts": dict(sorted(suffix_counts.items())),
        },
    }

    output_root.mkdir(parents=True, exist_ok=True)
    _write_json(output_root / "source_inventory.json", result)
    return result


__all__ = ["inventory_sources"]
