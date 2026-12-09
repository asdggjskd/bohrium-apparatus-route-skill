"""Source-located evidence normalization and exact quote checks."""
from __future__ import annotations

import csv
import hashlib
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

from .caseio import resolve_input_file


_LOCATOR_KEYS = ("page", "line", "field", "row")
_MISSING = object()


class _LocatorError(ValueError):
    """An evidence locator is invalid or unsupported for its source type."""


def normalize_evidence(items: list[Any]) -> list[dict[str, Any]]:
    normalized = []
    for index, raw in enumerate(items or [], 1):
        if not isinstance(raw, dict):
            raw = {"claim": str(raw)}
        item = dict(raw)
        source = item.get("source") if isinstance(item.get("source"), dict) else {}
        for key in ("file", "path", "page", "row", "field", "line", "quote", "column", "section"):
            if key not in item and key in source:
                item[key] = source[key]
        if "file" not in item and "path" in item:
            item["file"] = item["path"]
        item["id"] = str(item.get("id") or f"ev-{index:03d}")
        item["claim"] = str(item.get("claim") or "Source-backed graphical element")
        item["quote"] = str(item.get("quote") or "")
        normalized.append(item)
    return normalized


def _pdf_text(path: Path, page: Any) -> str:
    page_number = None
    try:
        page_number = int(page) if page is not None else None
    except (TypeError, ValueError):
        return ""
    try:
        import fitz  # type: ignore
        with fitz.open(path) as document:
            if page_number is not None:
                if page_number < 1 or page_number > len(document):
                    return ""
                return document[page_number - 1].get_text()
            return "\n\f\n".join(p.get_text() for p in document)
    except Exception:
        pass
    executable = shutil.which("pdftotext")
    if not executable:
        return ""
    command = [executable, "-layout"]
    if page_number is not None:
        command += ["-f", str(page_number), "-l", str(page_number)]
    command += [str(path), "-"]
    try:
        completed = subprocess.run(command, capture_output=True, timeout=45, check=False)
        return completed.stdout.decode("utf-8", errors="replace") if completed.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _field_value(value: Any, dotted: str) -> Any:
    """Resolve a dotted object/list path, distinguishing missing from JSON null."""
    if not dotted or any(not part for part in dotted.split(".")):
        return _MISSING
    current = value
    for part in dotted.split("."):
        if isinstance(current, dict):
            if part not in current:
                return _MISSING
            current = current[part]
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            return _MISSING
    return current


def _provided(item: dict[str, Any], key: str) -> bool:
    value = item.get(key)
    return value is not None and (not isinstance(value, str) or bool(value.strip()))


def _positive_integer(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, str) and value.isdigit():
        number = int(value)
        return number if number > 0 else None
    return None


def _require_supported_locators(item: dict[str, Any], allowed: set[str], source_kind: str) -> None:
    unsupported = [key for key in (*_LOCATOR_KEYS, "column") if key not in allowed and _provided(item, key)]
    if unsupported:
        raise _LocatorError(
            f"Unsupported locator(s) for {source_kind}: {', '.join(unsupported)}; "
            "the quote was not searched for elsewhere."
        )


def _json_value_text(value: Any) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def _verify_pdf(path: Path, item: dict[str, Any], quote: str) -> bool:
    _require_supported_locators(item, {"page"}, "PDF")
    page_number = _positive_integer(item.get("page"))
    if page_number is None:
        raise _LocatorError("PDF evidence requires a valid 1-based page locator.")
    # A page-scoped extraction prevents a quote on another page from passing.
    return quote in _pdf_text(path, page_number)


def _verify_text(path: Path, item: dict[str, Any], quote: str) -> bool:
    _require_supported_locators(item, {"line"}, "text")
    line_number = _positive_integer(item.get("line"))
    if line_number is None:
        raise _LocatorError("Text evidence requires a valid physical 1-based line locator.")
    text = path.read_text(encoding="utf-8-sig", errors="strict")
    lines = text.splitlines()
    if line_number > len(lines):
        raise _LocatorError(f"Text line {line_number} is outside the source file.")
    return quote in lines[line_number - 1]


def _verify_json(path: Path, item: dict[str, Any], quote: str) -> bool:
    _require_supported_locators(item, {"field", "row"}, "JSON")
    has_field = _provided(item, "field")
    has_row = _provided(item, "row")
    if not has_field and not has_row:
        raise _LocatorError("JSON evidence requires a dotted field or a 1-based array row locator.")

    data = json.loads(path.read_text(encoding="utf-8-sig", errors="strict"))
    target = data
    if has_row:
        row_number = _positive_integer(item.get("row"))
        if row_number is None:
            raise _LocatorError("JSON row must be a 1-based array record number.")
        if not isinstance(data, list):
            raise _LocatorError("JSON row locator requires the top-level value to be an array.")
        if row_number > len(data):
            raise _LocatorError(f"JSON row {row_number} is outside the source array.")
        target = data[row_number - 1]
    if has_field:
        field = item.get("field")
        if not isinstance(field, str) or not field.strip():
            raise _LocatorError("JSON field must be a non-empty dotted field path.")
        # With both locators, row first selects the record and field is resolved within it.
        target = _field_value(target, field)
        if target is _MISSING:
            raise _LocatorError(f"JSON field was not found at the stated locator: {field}")
    return quote in _json_value_text(target)


def _verify_delimited(path: Path, item: dict[str, Any], quote: str, delimiter: str) -> bool:
    source_kind = "CSV" if delimiter == "," else "TSV"
    _require_supported_locators(item, {"row", "column"}, source_kind)
    row_number = _positive_integer(item.get("row"))
    if row_number is None:
        raise _LocatorError(f"{source_kind} evidence requires a valid 1-based data row excluding the header.")

    with path.open("r", encoding="utf-8-sig", errors="strict", newline="") as source:
        records = list(csv.reader(source, delimiter=delimiter))
    if not records:
        raise _LocatorError(f"{source_kind} source has no header row.")
    header, data_rows = records[0], records[1:]
    if row_number > len(data_rows):
        raise _LocatorError(f"{source_kind} data row {row_number} is outside the source (header excluded).")
    record = data_rows[row_number - 1]

    if _provided(item, "column"):
        column = item.get("column")
        if not isinstance(column, str) or not column:
            raise _LocatorError(f"{source_kind} column must be an exact header name.")
        matches = [index for index, name in enumerate(header) if name == column]
        if len(matches) != 1:
            raise _LocatorError(f"{source_kind} column header is missing or ambiguous: {column}")
        column_index = matches[0]
        if column_index >= len(record):
            raise _LocatorError(f"{source_kind} data row has no value for column: {column}")
        return quote in record[column_index]
    # With no column, the quote must occur in this parsed data row only.
    return quote in delimiter.join(record)


def _verify_at_locator(path: Path, item: dict[str, Any], quote: str) -> bool:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return _verify_pdf(path, item, quote)
    if suffix == ".json":
        return _verify_json(path, item, quote)
    if suffix == ".csv":
        return _verify_delimited(path, item, quote, ",")
    if suffix == ".tsv":
        return _verify_delimited(path, item, quote, "\t")
    return _verify_text(path, item, quote)


def verify_evidence(items: list[Any], base_dir: str | Path, out_dir: str | Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    evidence = normalize_evidence(items)
    base = Path(base_dir)
    source_hashes: dict[str, str] = {}
    id_counts: dict[str, int] = {}
    for item in evidence:
        id_counts[item["id"]] = id_counts.get(item["id"], 0) + 1
    duplicate_ids = sorted(item_id for item_id, count in id_counts.items() if count > 1)
    duplicate_id_set = set(duplicate_ids)
    passed = 0

    for item in evidence:
        file_value = item.get("file")
        quote = item.get("quote", "")
        check: dict[str, Any] = {"result": "fail", "detail": ""}
        if item["id"] in duplicate_id_set:
            check["detail"] = f"Duplicate evidence id rejected: {item['id']}"
        elif not file_value:
            check["detail"] = "Missing source file locator."
        elif not quote:
            check["detail"] = "Missing verbatim source quote."
        elif not any(_provided(item, key) for key in _LOCATOR_KEYS):
            check["detail"] = "Missing exact locator: at least one of page, line, field, or row is required."
        else:
            path = resolve_input_file(str(file_value), base)
            if path is None:
                check["detail"] = f"Source file not found: {file_value}"
            else:
                try:
                    source_hashes[str(path)] = hashlib.sha256(path.read_bytes()).hexdigest()
                    hit = _verify_at_locator(path, item, quote)
                    check["result"] = "pass" if hit else "fail"
                    check["detail"] = (
                        "Exact quote and locator verified."
                        if hit
                        else "Quote was not found at the stated locator; no whitespace-relaxed or alternate-location match was accepted."
                    )
                except _LocatorError as exc:
                    check["detail"] = str(exc)
                except Exception as exc:
                    check["detail"] = f"Source verification error: {exc}"
        item["source_check"] = check
        passed += check["result"] == "pass"

    report = {
        "total": len(evidence),
        "passed": passed,
        "failed": len(evidence) - passed,
        "verbatim_policy": "exact substring at a valid source-specific locator; no whitespace-relaxed or alternate-location match",
        "source_sha256": source_hashes,
        "duplicate_ids": duplicate_ids,
        "by_id": {item["id"]: item["source_check"] for item in evidence},
        "items": [{"id": item["id"], **item["source_check"]} for item in evidence],
    }
    destination = Path(out_dir)
    destination.mkdir(parents=True, exist_ok=True)
    (destination / "evidence_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    (destination / "evidence.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return evidence, report
