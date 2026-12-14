#!/usr/bin/env python3
"""Portable /input -> /app/work -> /app/output runtime entry point."""
from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from ga import GAError, VERSION, file_record, read_json, render_document, sha256, write_json  # noqa: E402


def inventory(input_dir: Path) -> tuple[list[dict], list[str]]:
    records = []
    limitations = []
    for path in sorted(input_dir.rglob("*")):
        relative = str(path.relative_to(input_dir))
        if path.is_symlink():
            limitations.append(f"Skipped symbolic link: {relative}")
            continue
        if path.is_file():
            try:
                records.append({"path": relative, "bytes": path.stat().st_size,
                                "suffix": path.suffix.lower(), "sha256": sha256(path)})
            except OSError as exc:
                limitations.append(f"Could not inventory {relative}: {exc}")
    return records, limitations


def degraded_spec(case_id: str, output_contract: dict, materials: list[dict]) -> dict:
    sources = [{"id": f"S{index}", "path": item["path"], "kind": "uninterpreted-input"}
               for index, item in enumerate(materials, 1)]
    return {
        "case_id": case_id,
        "output_contract": copy.deepcopy(output_contract),
        "title": "Graphical abstract — evidence mapping unavailable",
        "canvas": {"width": 1200, "height": 675, "thumbnail_width": 600, "background": "#F4F7FA"},
        "reading_order": ["question", "method", "result", "conclusion"],
        "question": {"text": "No evidence-linked question was supplied.", "source_ids": []},
        "method": {"steps": [{"label": "No method summary supplied", "kind": "schematic"}], "source_ids": []},
        "claims": [],
        "primary_claim_id": None,
        "result": {"kind": "evidence-gap", "message": "NO QUANTITATIVE RESULT PLOTTED — provide an evidence-mapped specification with source locators, groups, units, and scale."},
        "conclusion": {"text": "No scientific conclusion is asserted.", "qualifiers": ["The input materials were inventoried but not interpreted by this fallback"], "source_ids": []},
        "sources": sources,
        "limitations": ["No graphical_abstract.json or case.graphical_abstract_spec was available; this is a deliberate no-evidence fallback, not a completed research abstract."]
    }


def write_failure(output_dir: Path, case_id, output_contract, message: str, materials=None) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    result = {
        "case_id": case_id,
        "output_contract": copy.deepcopy(output_contract),
        "status": "failed",
        "primary_result": None,
        "files": [],
        "sources": materials or [],
        "limitations": [message],
        "changes": [],
        "checks": {"status": "failed", "errors": [message]},
        "version": VERSION,
    }
    write_json(output_dir / "result.json", result)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, default=Path("/input"))
    parser.add_argument("--work-dir", type=Path, default=Path("/app/work"))
    parser.add_argument("--output-dir", type=Path, default=Path("/app/output"))
    parser.add_argument("--spec", type=Path, help="Optional explicit specification; default: WORK/graphical_abstract.json")
    args = parser.parse_args(argv)
    case = {}
    case_id = "unavailable"
    output_contract = {}
    materials = []
    try:
        args.work_dir.mkdir(parents=True, exist_ok=True)
        args.output_dir.mkdir(parents=True, exist_ok=True)
        case_path = args.input_dir / "case.json"
        task_path = args.input_dir / "task.md"
        if not case_path.is_file():
            raise GAError(f"Required input is missing: {case_path}")
        if not task_path.is_file():
            raise GAError(f"Required input is missing: {task_path}")
        case = read_json(case_path)
        if not isinstance(case, dict):
            raise GAError("case.json must contain a JSON object")
        case_id = case.get("case_id")
        if not isinstance(case_id, (str, int)) or not str(case_id).strip():
            raise GAError("case.json needs a non-empty case_id")
        output_contract = case.get("output_contract")
        if not isinstance(output_contract, dict):
            raise GAError("case.json output_contract must be an object; no fields may be dropped")
        task_text = task_path.read_text(encoding="utf-8-sig")
        if not task_text.strip():
            raise GAError("task.md is empty")
        materials, inventory_limits = inventory(args.input_dir)
        write_json(args.work_dir / "material_inventory.json", {"materials": materials, "limitations": inventory_limits})
        write_json(args.work_dir / "runtime_checklist.json", {
            "case_id": case_id,
            "output_contract_preserved_verbatim": True,
            "task_bytes": len(task_text.encode("utf-8")),
            "required_actions_before_complete": [
                "Confirm canvas and editing constraints from task.md",
                "Verify every claim against actual material locators",
                "Confirm units, groups, direction, scale, legend, and qualifiers",
                "Perform target-size and thumbnail visual review"
            ],
            "source_spec": str(args.spec or args.work_dir / "graphical_abstract.json")
        })
        spec_path = args.spec or args.work_dir / "graphical_abstract.json"
        degraded = False
        if spec_path.is_file():
            spec = read_json(spec_path)
        elif isinstance(case.get("graphical_abstract_spec"), dict):
            spec = copy.deepcopy(case["graphical_abstract_spec"])
        else:
            spec = degraded_spec(str(case_id), output_contract, materials)
            degraded = True
        spec["case_id"] = case_id
        spec["output_contract"] = copy.deepcopy(output_contract)
        write_json(args.work_dir / "graphical_abstract.resolved.json", spec)
        result = render_document(spec, args.output_dir)
        result["case_id"] = case_id
        result["output_contract"] = copy.deepcopy(output_contract)
        source_payload = {"specification_sources": spec["sources"], "input_inventory": materials}
        result["sources"] = source_payload
        write_json(args.output_dir / "sources.json", source_payload)
        for record in result["files"]:
            if record["path"] == "sources.json":
                record.update(file_record(args.output_dir / "sources.json", args.output_dir))
        result["limitations"] = inventory_limits + result["limitations"]
        if degraded:
            result["status"] = "degraded"
            result["limitations"].append("Core evidence specification missing; no research claim, chart, or conclusion was generated.")
        result["changes"].insert(0, {"type": "runtime", "input": str(args.input_dir), "work": str(args.work_dir),
                                     "task": "task.md read; constraints require agent interpretation and confirmation"})
        write_json(args.output_dir / "result.json", result)
        print(json.dumps({"status": result["status"], "case_id": case_id, "output": str(args.output_dir)}, ensure_ascii=False))
        return 0
    except (GAError, OSError, UnicodeError, json.JSONDecodeError) as exc:
        message = str(exc)
        write_failure(args.output_dir, case_id, output_contract, message, materials)
        print(f"ERROR: {message}; failure recorded in {args.output_dir / 'result.json'}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
