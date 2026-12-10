"""Input loading and output-contract discovery; no scientific inference."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def _missing(field: str, reason: str) -> dict[str, str]:
    return {"field": field, "reason": reason}


def _contract_keys(contract: Any) -> list[str]:
    if isinstance(contract, str):
        try:
            contract = json.loads(contract)
        except json.JSONDecodeError:
            return []
    if isinstance(contract, list):
        keys = []
        for item in contract:
            if isinstance(item, str):
                keys.append(item)
            elif isinstance(item, dict):
                key = next((item.get(k) for k in ("name", "key", "field", "id") if item.get(k)), None)
                if key:
                    keys.append(str(key))
        return list(dict.fromkeys(keys))
    if not isinstance(contract, dict):
        return []
    if isinstance(contract.get("properties"), dict):
        return list(contract["properties"])
    if isinstance(contract.get("fields"), dict):
        return list(contract["fields"])
    if isinstance(contract.get("fields"), list):
        return _contract_keys(contract["fields"])
    if isinstance(contract.get("required"), list) and all(isinstance(item, str) for item in contract["required"]):
        return list(dict.fromkeys(contract["required"]))
    for nested in ("output_contract", "contract", "outputs"):
        if nested in contract and isinstance(contract[nested], (dict, list)):
            return _contract_keys(contract[nested])
    metadata = {"title", "description", "version", "required", "type", "$schema"}
    return [str(k) for k in contract if k not in metadata]


def find_contract(case: dict[str, Any]) -> tuple[Any, str | None]:
    containers = [case]
    for key in ("task", "input", "workorder", "specification"):
        if isinstance(case.get(key), dict):
            containers.append(case[key])
    for container in containers:
        for key in ("output_contract", "contract", "contracts", "spec"):
            if key in container:
                keys = _contract_keys(container[key])
                if keys:
                    return container[key], key
    return None, None


def find_graph(case: dict[str, Any]) -> dict[str, Any] | None:
    """Find an explicitly supplied graph; never infer entities from prose."""
    seen: set[int] = set()

    def visit(value: Any, depth: int) -> dict[str, Any] | None:
        if depth > 6 or not isinstance(value, dict) or id(value) in seen:
            return None
        seen.add(id(value))
        if any(k in value for k in ("parts", "route", "source_svg")) and any(
            k in value for k in ("parts", "pipes", "steps", "route", "edits")
        ):
            return value
        for key in ("graph", "workorder", "input", "data", "drawing", "source"):
            if key in value and isinstance(value[key], dict):
                found = visit(value[key], depth + 1)
                if found is not None:
                    return found
        return None

    return visit(case, 0)


def load_case(case_path: str | Path) -> dict[str, Any]:
    path = Path(case_path).resolve()
    result: dict[str, Any] = {
        "path": path,
        "base_dir": path.parent,
        "case": {},
        "case_id": "missing_information: case_id",
        "contract": None,
        "contract_key": None,
        "contract_keys": [],
        "task_path": None,
        "task_text": "",
        "parse": {"status": "failed", "notes": []},
        "missing_information": [],
    }
    try:
        with path.open("r", encoding="utf-8-sig") as handle:
            case = json.load(handle)
        if not isinstance(case, dict):
            raise ValueError("case.json root must be an object")
        result["case"] = case
        result["parse"] = {"status": "ok", "notes": []}
    except Exception as exc:
        result["missing_information"].append(_missing("case.json", f"Cannot read valid JSON: {exc}"))
        return result

    case_id = case.get("case_id") or case.get("id")
    if case_id is None or str(case_id).strip() == "":
        result["missing_information"].append(_missing("case_id", "Required input identifier is absent."))
    else:
        result["case_id"] = str(case_id)

    contract, contract_key = find_contract(case)
    result["contract"] = contract
    result["contract_key"] = contract_key
    result["contract_keys"] = _contract_keys(contract)
    if not result["contract_keys"]:
        result["missing_information"].append(
            _missing("output_contract", "No machine-readable output fields could be determined.")
        )

    candidates = [path.parent / "task.md", Path("/input/task.md")]
    task_path = next((p for p in candidates if p.is_file()), None)
    if task_path is not None:
        try:
            result["task_text"] = task_path.read_text(encoding="utf-8-sig")
            result["task_path"] = task_path
        except Exception as exc:
            result["parse"]["notes"].append(f"task.md could not be read: {exc}")
    if not result["task_text"]:
        task = case.get("task") or case.get("instruction") or case.get("prompt")
        if isinstance(task, str):
            result["task_text"] = task
        elif isinstance(task, dict):
            for key in ("instruction", "prompt", "description", "task_md"):
                if isinstance(task.get(key), str):
                    result["task_text"] = task[key]
                    break
    if not result["task_text"]:
        result["parse"]["status"] = "partial"
        result["parse"]["notes"].append("No task.md or textual task instruction was found; structured input remains usable.")
    return result


def resolve_input_file(locator: str | Path, base_dir: Path) -> Path | None:
    path = Path(locator)
    candidates = [path] if path.is_absolute() else [base_dir / path, Path("/input") / path, Path("/app/work") / path]
    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate.resolve()
        except OSError:
            continue
    return None
