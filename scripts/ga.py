#!/usr/bin/env python3
"""Evidence-mapped graphical abstracts: render, locally patch, and validate."""
from __future__ import annotations

import argparse
import copy
import datetime as dt
import hashlib
import json
import math
import re
import shutil
import sys
import unicodedata
import xml.etree.ElementTree as ET
from pathlib import Path

SVG_NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG_NS)
N = lambda tag: f"{{{SVG_NS}}}{tag}"
VERSION = "1.1.0"
PALETTE = ["#276FBF", "#D1495B", "#2A9D8F", "#E09F3E", "#6C5B7B", "#59656F"]
LAYERS = ["background", "question", "method", "result", "conclusion", "annotations"]


class GAError(ValueError):
    pass


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def read_json(path: Path):
    with path.open("r", encoding="utf-8-sig") as handle:
        return json.load(handle)


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def finite(value, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise GAError(f"{label} must be a finite number")
    return float(value)


def require_text(value, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise GAError(f"{label} must be non-empty text")
    return value.strip()


def safe_xml(svg_bytes: bytes) -> ET.Element:
    if len(svg_bytes) > 25 * 1024 * 1024:
        raise GAError("SVG exceeds the 25 MB input limit")
    upper = svg_bytes.upper()
    if b"<!DOCTYPE" in upper or b"<!ENTITY" in upper:
        raise GAError("DOCTYPE and ENTITY are forbidden in SVG input")
    try:
        root = ET.fromstring(svg_bytes)
    except ET.ParseError as exc:
        raise GAError(f"Invalid SVG XML: {exc}") from exc
    if root.tag not in (N("svg"), "svg"):
        raise GAError("Root element is not SVG")
    ids = set()
    for element in root.iter():
        tag = element.tag.rsplit("}", 1)[-1].lower()
        if tag in {"script", "foreignobject"}:
            raise GAError(f"Forbidden SVG element: {tag}")
        element_id = element.get("id")
        if element_id:
            if element_id in ids:
                raise GAError(f"Duplicate SVG id: {element_id}")
            ids.add(element_id)
        for key, value in element.attrib.items():
            lowered = key.lower()
            if lowered.startswith("on"):
                raise GAError(f"Event handler attribute forbidden: {key}")
            if lowered.rsplit("}", 1)[-1] == "href" and value:
                href = value.strip().lower()
                if href.startswith(("http:", "https:", "file:", "ftp:", "//")):
                    raise GAError(f"External SVG resource forbidden: {value}")
    return root


def group_map(spec: dict) -> dict:
    return {group["id"]: group for group in spec.get("result", {}).get("groups", [])}


def parse_numeric_label(raw):
    try:
        return finite(float(raw),"label")
    except ValueError as exc:
        raise GAError("Expected a numeric label followed by its unit") from exc


def check_table(result):
    """Bind plotted values to actual unaggregated CSV records."""
    import csv, hashlib, io
    cfg=result["csv"]
    try:
        data=Path(cfg["path"]).read_bytes()
        digest=hashlib.sha256(data).hexdigest()
        if cfg.get("sha256",digest)!=digest:
            raise GAError("CSV version changed")
        cfg["sha256"]=digest
        reader=csv.DictReader(io.StringIO(data.decode("utf-8-sig")))
        if not reader.fieldnames or len(set(reader.fieldnames))!=len(reader.fieldnames):
            raise GAError("Missing or duplicate CSV headers")
        rows={}
        for row in reader:
            key=row[cfg["group"]]
            if not key or key in rows:
                raise GAError("Empty or ambiguous CSV group")
            rows[key]=(reader.line_num,row)
        for g in result["groups"]:
            line,row=rows[g["label"]]
            if row[cfg["unit"]]!=result["unit"]:
                raise GAError(f"Unit mismatch at CSV line {line}")
            for k in ("value","error"):
                if k in g or k in cfg:
                    if parse_numeric_label(row[cfg[k]])!=g[k]:
                        raise GAError(f"CSV {k} mismatch at line {line}")
            g["csv_line"]=line
    except (KeyError,TypeError,UnicodeError,csv.Error,OSError) as exc:
        raise GAError(f"Cannot bind source CSV: {exc}") from exc


def validate_spec(spec: dict) -> list[str]:
    if not isinstance(spec, dict):
        raise GAError("Specification must be a JSON object")
    for key in ["title", "canvas", "question", "method", "claims", "result", "conclusion", "sources"]:
        if key not in spec:
            raise GAError(f"Missing specification field: {key}")
    canvas = spec["canvas"]
    width = finite(canvas.get("width"), "canvas.width")
    height = finite(canvas.get("height"), "canvas.height")
    if not (800 <= width <= 5000 and 450 <= height <= 5000):
        raise GAError("Canvas width/height must be within 800–5000 and 450–5000 user units")
    thumb = finite(canvas.get("thumbnail_width", 600), "canvas.thumbnail_width")
    if not 240 <= thumb <= width:
        raise GAError("thumbnail_width must be between 240 and canvas width")
    order = spec.get("reading_order", ["question", "method", "result", "conclusion"])
    if order != ["question", "method", "result", "conclusion"]:
        raise GAError("This deterministic layout supports question → method → result → conclusion only")
    require_text(spec["title"], "title")
    require_text(spec["question"].get("text"), "question.text")
    require_text(spec["conclusion"].get("text"), "conclusion.text")
    steps = spec["method"].get("steps")
    if not isinstance(steps, list) or not 1 <= len(steps) <= 4:
        raise GAError("method.steps must contain 1–4 items")
    for index, step in enumerate(steps):
        require_text(step.get("label"), f"method.steps[{index}].label")
        if step.get("kind", "schematic") != "schematic":
            raise GAError("Method steps must be explicitly marked schematic")

    sources = spec["sources"]
    if not isinstance(sources, list):
        raise GAError("sources must be a list")
    source_ids = set()
    for index, source in enumerate(sources):
        source_id = require_text(source.get("id"), f"sources[{index}].id")
        if source_id in source_ids:
            raise GAError(f"Duplicate source id: {source_id}")
        source_ids.add(source_id)
        require_text(source.get("path"), f"source {source_id}.path")
        require_text(source.get("kind", "input"), f"source {source_id}.kind")
    for section in [spec["question"], spec["method"], spec["conclusion"]]:
        for source_id in section.get("source_ids", []):
            if source_id not in source_ids:
                raise GAError(f"Unknown section source id: {source_id}")

    claims = spec["claims"]
    if not isinstance(claims, list):
        raise GAError("claims must be a list")
    claim_ids = set()
    selected = []
    for index, claim in enumerate(claims):
        claim_id = require_text(claim.get("id"), f"claims[{index}].id")
        if claim_id in claim_ids:
            raise GAError(f"Duplicate claim id: {claim_id}")
        claim_ids.add(claim_id)
        require_text(claim.get("statement"), f"claim {claim_id}.statement")
        evidence = claim.get("evidence") or {}
        if evidence.get("source_id") not in source_ids:
            raise GAError(f"Claim {claim_id} has an unknown or missing evidence source")
        require_text(evidence.get("locator"), f"claim {claim_id}.evidence.locator")
        selection = claim.get("selection") or {}
        if not isinstance(selection.get("selected"), bool):
            raise GAError(f"Claim {claim_id} needs selection.selected=true/false")
        require_text(selection.get("reason"), f"claim {claim_id}.selection.reason")
        if selection["selected"]:
            selected.append(claim_id)
            if not claim.get("qualifiers"):
                raise GAError(f"Primary claim {claim_id} needs at least one qualifier")
        relationship = claim.get("relationship", "association")
        if relationship not in {"association", "causal", "descriptive", "uncertain"}:
            raise GAError(f"Claim {claim_id} has invalid relationship")
        if relationship == "causal":
            require_text(claim.get("causal_basis"), f"claim {claim_id}.causal_basis")
        elif claim.get("causal_basis"):
            raise GAError(f"Non-causal claim {claim_id} must not carry a causal basis")

    result = spec["result"]
    kind = result.get("kind")
    if kind not in {"bar", "evidence-gap"}:
        raise GAError("result.kind must be 'bar' or 'evidence-gap'")
    if kind == "evidence-gap":
        require_text(result.get("message"), "result.message")
        if selected:
            raise GAError("Evidence-gap output cannot have a selected quantitative claim")
        if spec.get("primary_claim_id") is not None:
            raise GAError("Evidence-gap output requires primary_claim_id=null")
        return []
    if len(selected) != 1:
        raise GAError("Bar output requires exactly one selected primary claim")
    primary_id = spec.get("primary_claim_id")
    if primary_id != selected[0] or result.get("claim_id") != primary_id:
        raise GAError("primary_claim_id, selected claim, and result.claim_id must agree")
    primary = next(claim for claim in claims if claim["id"] == primary_id)
    groups = result.get("groups")
    if not isinstance(groups, list) or not 2 <= len(groups) <= 6:
        raise GAError("Bar result requires 2–6 groups")
    if "csv" in result:
        check_table(result)
    group_ids = set()
    for index, group in enumerate(groups):
        group_id = require_text(group.get("id"), f"result.groups[{index}].id")
        if group_id in group_ids:
            raise GAError(f"Duplicate group id: {group_id}")
        group_ids.add(group_id)
        if "value_label" in group:
            label=require_text(group["value_label"],"value_label").strip().replace("−","-")
            unit=require_text(result.get("unit"),"unit")
            raw=label.removesuffix(unit).strip()
            if not label.endswith(unit) or parse_numeric_label(raw) != finite(group.get("value"),"value"):
                raise GAError(f"Conflicting value_label for {group_id}")
        require_text(group.get("label"), f"group {group_id}.label")
        finite(group.get("value"), f"group {group_id}.value")
        if "error" in group:
            if finite(group["error"], f"group {group_id}.error") < 0:
                raise GAError(f"group {group_id}.error cannot be negative")
        color = group.get("color", PALETTE[index])
        if not re.fullmatch(r"#[0-9A-Fa-f]{6}", color):
            raise GAError(f"group {group_id}.color must be #RRGGBB")
        group["color"] = color
    axis = result.get("y_axis") or {}
    y_min = finite(axis.get("min"), "y_axis.min")
    y_max = finite(axis.get("max"), "y_axis.max")
    if y_max <= y_min:
        raise GAError("y_axis.max must exceed y_axis.min")
    require_text(axis.get("label"), "y_axis.label")
    require_text(result.get("unit"), "result.unit")
    ticks = axis.get("ticks")
    if not isinstance(ticks, list) or len(ticks) < 2:
        raise GAError("y_axis.ticks needs at least two values")
    for tick in ticks:
        finite(tick, "y_axis tick")
        if not y_min <= tick <= y_max:
            raise GAError("y_axis tick lies outside axis limits")
    if any("error" in group for group in groups):
        require_text(result.get("error_meaning"), "result.error_meaning")
    for group in groups:
        value = group["value"]
        low = value - group.get("error", 0)
        high = value + group.get("error", 0)
        if low < y_min or high > y_max:
            raise GAError(f"Group {group['id']} value/error exceeds the declared scale")
    if y_min != 0 and not result.get("baseline_justification"):
        raise GAError("Non-zero bar baseline requires baseline_justification")
    if y_min > 0 or y_max < 0:
        raise GAError("Bar scale must include zero")
    direction = primary.get("direction")
    if direction not in {"decrease", "increase", "no_clear_difference", "not_applicable"}:
        raise GAError("Invalid or missing primary claim direction")
    if direction == "no_clear_difference":
        require_text(primary.get("uncertainty_evidence"), "primary claim uncertainty_evidence")
    comparison = primary.get("comparison")
    if comparison:
        reference = comparison.get("reference_group")
        target = comparison.get("target_group")
        if reference not in group_ids or target not in group_ids or reference == target:
            raise GAError("Primary comparison groups must be distinct declared group IDs")
        ref = group_map(spec)[reference]["value"]
        target_value = group_map(spec)[target]["value"]
        metric = comparison.get("metric")
        if metric == "absolute_difference":
            calculated = target_value - ref
        elif metric == "relative_percent":
            if ref == 0:
                raise GAError("Relative percent comparison cannot use a zero reference")
            calculated = 100 * (target_value - ref) / abs(ref)
        else:
            raise GAError("comparison.metric must be absolute_difference or relative_percent")
        stated = finite(comparison.get("value"), "comparison.value")
        if not math.isclose(stated, calculated, rel_tol=1e-7, abs_tol=1e-7):
            raise GAError(f"Claim comparison value {stated} does not match data {calculated}")
        require_text(comparison.get("unit"), "comparison.unit")
        if direction == "decrease" and not calculated < 0:
            raise GAError("Claim direction decrease conflicts with comparison")
        if direction == "increase" and not calculated > 0:
            raise GAError("Claim direction increase conflicts with comparison")
    return []


def char_em(character: str) -> float:
    if character == "\t":
        return 2.0
    if unicodedata.east_asian_width(character) in {"W", "F"}:
        return 1.0
    if character.isupper():
        return 0.64
    if character in "ilj.,:;!|'`":
        return 0.30
    return 0.56


def wrap_lines(text: str, font_size: float, max_width: float) -> list[str]:
    lines = []
    for paragraph in text.splitlines() or [""]:
        current = ""
        width = 0.0
        last_space_index = -1
        for character in paragraph:
            increment = char_em(character) * font_size
            if current and width + increment > max_width:
                if last_space_index >= 0:
                    lines.append(current[:last_space_index].strip())
                    current = current[last_space_index + 1:].lstrip() + character
                else:
                    lines.append(current.strip())
                    current = character
                width = sum(char_em(c) * font_size for c in current)
                last_space_index = current.rfind(" ")
            else:
                current += character
                width += increment
                if character.isspace():
                    last_space_index = len(current) - 1
        lines.append(current.strip())
    return lines


def add_text(parent, element_id: str, text: str, x: float, y: float, width: float,
             font_size: float, fill: str = "#17232D", weight: str = "normal",
             anchor: str = "start", max_lines: int = 4, line_height: float | None = None,
             extra: dict | None = None) -> ET.Element:
    lines = wrap_lines(text, font_size, width)
    if len(lines) > max_lines:
        raise GAError(f"Text {element_id} needs {len(lines)} lines; maximum is {max_lines}")
    leading = line_height or font_size * 1.35
    has_cjk = any("\u3400" <= character <= "\u9fff" for character in text)
    font_family = "Microsoft YaHei, Noto Sans CJK SC, SimSun, sans-serif" if has_cjk else "Arial, sans-serif"
    attrs = {
        "id": element_id, "x": f"{x:.2f}", "y": f"{y:.2f}",
        "font-family": font_family,
        "font-size": f"{font_size:.2f}", "font-weight": weight,
        "fill": fill, "text-anchor": anchor,
        "data-max-width": f"{width:.2f}", "data-max-lines": str(max_lines),
        "data-line-height": f"{leading:.2f}",
    }
    if extra:
        attrs.update(extra)
    node = ET.SubElement(parent, N("text"), attrs)
    for index, line in enumerate(lines):
        tspan = ET.SubElement(node, N("tspan"), {"x": f"{x:.2f}", "dy": "0" if index == 0 else f"{leading:.2f}"})
        tspan.text = line
    return node


def add_panel(parent, layer: str, x: float, y: float, width: float, height: float,
              title: str, accent: str, highlighted: bool = False) -> ET.Element:
    group = ET.SubElement(parent, N("g"), {"id": f"layer-{layer}"})
    ET.SubElement(group, N("rect"), {
        "id": f"panel-{layer}", "x": f"{x:.2f}", "y": f"{y:.2f}",
        "width": f"{width:.2f}", "height": f"{height:.2f}", "rx": "14",
        "fill": "#FFFFFF", "stroke": accent, "stroke-width": "3" if highlighted else "1.5",
        "data-layout-box": f"{x:.2f},{y:.2f},{width:.2f},{height:.2f}",
    })
    ET.SubElement(group, N("rect"), {
        "id": f"accent-{layer}", "x": f"{x:.2f}", "y": f"{y:.2f}",
        "width": "8", "height": f"{height:.2f}", "rx": "4", "fill": accent,
    })
    add_text(group, f"heading-{layer}", title, x + 22, y + 34, width - 44, 18,
             fill=accent, weight="bold", max_lines=1)
    return group


def number_label(value: float, unit: str) -> str:
    text = str(float(value)).removesuffix(".0")
    return f"{text}{unit}"


def build_svg(spec: dict) -> ET.Element:
    validate_spec(spec)
    canvas = spec["canvas"]
    width = float(canvas["width"])
    height = float(canvas["height"])
    root = ET.Element(N("svg"), {
        "width": str(int(round(width))), "height": str(int(round(height))),
        "viewBox": f"0 0 {width:g} {height:g}", "version": "1.1",
        "role": "img", "aria-label": spec["title"],
    })
    title_node = ET.SubElement(root, N("title"), {"id": "document-title"})
    title_node.text = spec["title"]
    desc = ET.SubElement(root, N("desc"), {"id": "document-description"})
    desc.text = "Evidence-mapped graphical abstract. Quantitative marks and schematic marks are labelled separately."
    background = ET.SubElement(root, N("g"), {"id": "layer-background"})
    ET.SubElement(background, N("rect"), {"id": "canvas-background", "x": "0", "y": "0",
                  "width": f"{width:g}", "height": f"{height:g}", "fill": canvas.get("background", "#F4F7FA")})
    synthetic = any(source.get("kind") == "synthetic" for source in spec["sources"])
    add_text(background, "main-title", spec["title"], width * 0.035, height * 0.078,
             width * 0.93, min(32, width / 36), weight="bold", max_lines=1)
    if synthetic:
        add_text(background, "synthetic-notice", "SYNTHETIC EXAMPLE — NOT RESEARCH EVIDENCE",
                 width * 0.035, height * 0.125, width * 0.93, 15, fill="#A33A2A", weight="bold", max_lines=1)

    margin = width * 0.035
    gap = width * 0.016
    top = height * 0.17
    conclusion_height = height * 0.19
    main_height = height - top - conclusion_height - margin * 1.35
    question_width = width * 0.21
    method_width = width * 0.28
    result_width = width - 2 * margin - 2 * gap - question_width - method_width
    qx = margin
    mx = qx + question_width + gap
    rx = mx + method_width + gap
    q = add_panel(root, "question", qx, top, question_width, main_height, "RESEARCH QUESTION", "#3E5C76")
    add_text(q, "question-text", spec["question"]["text"], qx + 24, top + 78,
             question_width - 46, 21, max_lines=6)
    add_text(q, "question-scope", "Question / scope", qx + 24, top + main_height - 24,
             question_width - 46, 14, fill="#59656F", max_lines=1)

    m = add_panel(root, "method", mx, top, method_width, main_height, "METHOD · SCHEMATIC", "#6C5B7B")
    steps = spec["method"]["steps"]
    available = main_height - 94
    step_height = min(58, available / max(1, len(steps)) - 15)
    for index, step in enumerate(steps, 1):
        sy = top + 64 + (index - 1) * (available / len(steps))
        ET.SubElement(m, N("rect"), {"id": f"method-step-{index}", "x": f"{mx + 28:.2f}",
                      "y": f"{sy:.2f}", "width": f"{method_width - 56:.2f}", "height": f"{step_height:.2f}",
                      "rx": "10", "fill": "#F0EBF5", "stroke": "#B9A8C9"})
        ET.SubElement(m, N("circle"), {"id": f"method-number-{index}-circle", "cx": f"{mx + 48:.2f}",
                      "cy": f"{sy + step_height / 2:.2f}", "r": "12", "fill": "#6C5B7B"})
        add_text(m, f"method-number-{index}", str(index), mx + 48, sy + step_height / 2 + 5,
                 24, 14, fill="#FFFFFF", weight="bold", anchor="middle", max_lines=1)
        add_text(m, f"method-step-{index}-text", step["label"], mx + 70, sy + step_height / 2 + 6,
                 method_width - 104, 17, max_lines=2)
        if index < len(steps):
            arrow_y = sy + step_height + 4
            ET.SubElement(m, N("path"), {"id": f"method-arrow-{index}",
                          "d": f"M {mx + method_width / 2:.2f} {arrow_y:.2f} v 8 m -4 -4 l 4 4 l 4 -4",
                          "fill": "none", "stroke": "#6C5B7B", "stroke-width": "1.8"})

    r = add_panel(root, "result", rx, top, result_width, main_height,
                  "CORE RESULT · DATA" if spec["result"]["kind"] == "bar" else "CORE RESULT · EVIDENCE GAP",
                  "#276FBF", highlighted=True)
    if spec["result"]["kind"] == "evidence-gap":
        ET.SubElement(r, N("rect"), {"id": "evidence-gap-box", "x": f"{rx + 28:.2f}", "y": f"{top + 72:.2f}",
                      "width": f"{result_width - 56:.2f}", "height": f"{main_height - 112:.2f}", "rx": "12",
                      "fill": "#F4F7FA", "stroke": "#8293A3", "stroke-dasharray": "8 6"})
        add_text(r, "evidence-gap-text", spec["result"]["message"], rx + 50, top + 130,
                 result_width - 100, 21, fill="#59656F", anchor="start", max_lines=5)
    else:
        primary = next(claim for claim in spec["claims"] if claim["id"] == spec["primary_claim_id"])
        add_text(r, "primary-claim-text", primary["statement"], rx + 24, top + 66,
                 result_width - 48, 18, weight="bold", max_lines=3,
                 extra={"data-claim-id": primary["id"], "data-source-id": primary["evidence"]["source_id"]})
        draw_bar_chart(r, spec, rx, top, result_width, main_height)

    conclusion_y = top + main_height + gap
    c = add_panel(root, "conclusion", margin, conclusion_y, width - 2 * margin,
                  conclusion_height, "CONCLUSION · WITH LIMITS", "#2A9D8F")
    add_text(c, "conclusion-text", spec["conclusion"]["text"], margin + 26, conclusion_y + 60,
             width - 2 * margin - 52, 20, weight="bold", max_lines=2)
    qualifiers = spec["conclusion"].get("qualifiers") or []
    if qualifiers:
        add_text(c, "conclusion-qualifiers", "Limits: " + "; ".join(qualifiers), margin + 26,
                 conclusion_y + conclusion_height - 22, width - 2 * margin - 52, 14,
                 fill="#59656F", max_lines=1)

    annotations = ET.SubElement(root, N("g"), {"id": "layer-annotations"})
    evidence_note = ("Solid bars = declared data; method boxes = schematic. Full sources and claim mapping accompany this figure."
                     if spec["result"]["kind"] == "bar" else
                     "No quantitative data plotted; method boxes = schematic. Source inventory and limitations accompany this figure.")
    add_text(annotations, "evidence-note", evidence_note,
             margin, height - 8, width - 2 * margin, 12, fill="#59656F", max_lines=1)
    return root


def draw_bar_chart(parent, spec: dict, x: float, y: float, width: float, height: float) -> None:
    result = spec["result"]
    axis = result["y_axis"]
    y_min, y_max = float(axis["min"]), float(axis["max"])
    chart = ET.SubElement(parent, N("g"), {"id": "result-chart", "data-claim-id": spec["primary_claim_id"]})
    plot_x = x + 62
    plot_y = y + 174
    plot_width = width - 86
    plot_height = max(85, height - 238)
    for index, tick in enumerate(axis["ticks"]):
        ty = plot_y + plot_height - (float(tick) - y_min) / (y_max - y_min) * plot_height
        ET.SubElement(chart, N("line"), {"id": f"grid-{index}", "x1": f"{plot_x:.2f}", "x2": f"{plot_x + plot_width:.2f}",
                      "y1": f"{ty:.2f}", "y2": f"{ty:.2f}", "stroke": "#D9E1E8", "stroke-width": "1"})
        add_text(chart, f"tick-{index}", number_label(float(tick), ""), plot_x - 10, ty + 5, 48, 13,
                 fill="#59656F", anchor="end", max_lines=1)
    add_text(chart, "y-axis-label", axis["label"], plot_x, plot_y - 36, plot_width, 14,
             fill="#3E5C76", weight="bold", max_lines=1)
    ET.SubElement(chart, N("line"), {"id": "y-axis", "x1": f"{plot_x:.2f}", "x2": f"{plot_x:.2f}",
                  "y1": f"{plot_y:.2f}", "y2": f"{plot_y + plot_height:.2f}", "stroke": "#3E5C76", "stroke-width": "1.5"})
    zero_y = plot_y + plot_height - (0 - y_min) / (y_max - y_min) * plot_height
    ET.SubElement(chart, N("line"), {"id": "zero-baseline", "x1": f"{plot_x:.2f}", "x2": f"{plot_x + plot_width:.2f}",
                  "y1": f"{zero_y:.2f}", "y2": f"{zero_y:.2f}", "stroke": "#3E5C76", "stroke-width": "1.5"})
    groups = result["groups"]
    slot = plot_width / len(groups)
    for index, group in enumerate(groups):
        group_id = group["id"]
        center = plot_x + slot * (index + 0.5)
        bar_width = min(68, slot * 0.56)
        value = float(group["value"])
        value_y = plot_y + plot_height - (value - y_min) / (y_max - y_min) * plot_height
        rect_y = min(value_y, zero_y)
        rect_height = abs(zero_y - value_y)
        ET.SubElement(chart, N("g"), {"id": f"bar-{group_id}", "data-group-id": group_id})
        bar_group = chart[-1]
        ET.SubElement(bar_group, N("rect"), {
            "id": f"bar-{group_id}-rect", "x": f"{center - bar_width / 2:.2f}", "y": f"{rect_y:.2f}",
            "width": f"{bar_width:.2f}", "height": f"{max(0.5, rect_height):.2f}", "rx": "3",
            "fill": group["color"], "data-plot-y": f"{plot_y:.2f}", "data-plot-height": f"{plot_height:.2f}",
            "data-y-min": f"{y_min:g}", "data-y-max": f"{y_max:g}",
        })
        if "error" in group:
            error = float(group["error"])
            low_y = plot_y + plot_height - (value - error - y_min) / (y_max - y_min) * plot_height
            high_y = plot_y + plot_height - (value + error - y_min) / (y_max - y_min) * plot_height
            ET.SubElement(bar_group, N("line"), {"id": f"bar-{group_id}-error", "x1": f"{center:.2f}", "x2": f"{center:.2f}",
                          "y1": f"{low_y:.2f}", "y2": f"{high_y:.2f}", "stroke": "#17232D", "stroke-width": "1.6"})
            for suffix, ey in [("low", low_y), ("high", high_y)]:
                ET.SubElement(bar_group, N("line"), {"id": f"bar-{group_id}-error-{suffix}",
                              "x1": f"{center - 7:.2f}", "x2": f"{center + 7:.2f}", "y1": f"{ey:.2f}", "y2": f"{ey:.2f}",
                              "stroke": "#17232D", "stroke-width": "1.6"})
        value_label = group.get("value_label", number_label(value, result["unit"]))
        label_y = value_y - 9 if value >= 0 else value_y + 18
        add_text(bar_group, f"bar-{group_id}-value", value_label, center, label_y, slot * 0.9, 15,
                 weight="bold", anchor="middle", max_lines=1)
        add_text(bar_group, f"bar-{group_id}-label", group["label"], center, plot_y + plot_height + 23,
                 slot * 0.94, 14, anchor="middle", max_lines=1)
        legend_x = plot_x + index * min(150, plot_width / len(groups))
        ET.SubElement(chart, N("rect"), {"id": f"legend-{group_id}-swatch", "x": f"{legend_x:.2f}", "y": f"{plot_y - 22:.2f}",
                      "width": "12", "height": "12", "rx": "2", "fill": group["color"]})
        add_text(chart, f"legend-{group_id}", group["label"], legend_x + 18, plot_y - 11,
                 min(128, plot_width / len(groups) - 20), 12, fill="#59656F", max_lines=1)
    if result.get("note"):
        add_text(chart, "result-note", result["note"], plot_x, y + height - 14, plot_width, 12,
                 fill="#59656F", max_lines=1)


def svg_bytes(root: ET.Element) -> bytes:
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def export_all(root: ET.Element, spec: dict, output_dir: Path) -> dict:
    output_dir.mkdir(parents=True, exist_ok=True)
    svg_path = output_dir / "graphical_abstract.svg"
    png_path = output_dir / "graphical_abstract.png"
    pdf_path = output_dir / "graphical_abstract.pdf"
    thumb_path = output_dir / "graphical_abstract_thumb.png"
    payload = svg_bytes(root)
    svg_path.write_bytes(payload)
    w,h = [round(float(spec["canvas"][k])) for k in ("width","height")]
    try:
        import cairosvg
    except (ImportError, OSError):
        try:
            import pymupdf as mu
            with mu.open(stream=payload,filetype="svg") as doc:
                page=doc[0]
                if abs(page.rect.width*h/page.rect.height-w)>1:
                    raise GAError("Source aspect ratio differs from canvas")
                page.get_pixmap(matrix=mu.Matrix(w/page.rect.width,h/page.rect.height)).save(str(png_path))
                pdf_path.write_bytes(doc.convert_to_pdf())
            renderer="PyMuPDF "+mu.VersionBind
            cairosvg=None
        except Exception as exc:
            raise GAError(f"SVG fallback failed: {exc}") from exc
    else:
        renderer="CairoSVG"
        try:
            cairosvg.svg2png(bytestring=payload,write_to=str(png_path),output_width=w,output_height=h,unsafe=False)
            cairosvg.svg2pdf(bytestring=payload,write_to=str(pdf_path),unsafe=False)
        except Exception as exc:
            raise GAError(f"SVG export failed: {exc}") from exc
    try:
        from PIL import Image
    except ImportError as exc:
        raise GAError("Pillow is required to reopen PNG and create the thumbnail") from exc
    with Image.open(png_path) as image:
        image.load()
        thumb_width = int(spec["canvas"].get("thumbnail_width", 600))
        thumb_height = int(round(image.height * thumb_width / image.width))
        thumbnail = image.resize((thumb_width, thumb_height), Image.Resampling.LANCZOS)
        thumbnail.save(thumb_path, format="PNG")
    return {"svg": svg_path, "png": png_path, "pdf": pdf_path, "thumbnail": thumb_path,
            "renderer": renderer, "cairosvg_version": getattr(cairosvg, "__version__", "unknown")}


def file_record(path: Path, output_dir: Path) -> dict:
    return {"path": path.name if path.parent == output_dir else str(path),
            "bytes": path.stat().st_size, "sha256": sha256(path)}


def evidence_and_mapping(spec: dict) -> tuple[dict, dict, list]:
    evidence = {"case_id": spec.get("case_id"), "primary_claim_id": spec.get("primary_claim_id"),
                "candidate_claims": spec["claims"],
                "selection_policy": "One directly relevant claim with traceable evidence; unselected claims retain their reasons."}
    mappings = []
    for claim in spec["claims"]:
        selected = claim["selection"]["selected"]
        quantitative_ids = []
        if selected and spec["result"]["kind"] == "bar":
            for group in spec["result"]["groups"]:
                quantitative_ids.extend([f"bar-{group['id']}-rect", f"bar-{group['id']}-value",
                                         f"bar-{group['id']}-label", f"legend-{group['id']}", f"legend-{group['id']}-swatch"])
        mappings.append({"claim_id": claim["id"], "source_id": claim["evidence"]["source_id"],
                         "source_locator": claim["evidence"]["locator"],
                         "element_ids": (["primary-claim-text", "result-chart"] + quantitative_ids) if selected else [],
                         "role": "primary_result" if selected else "not_drawn",
                         "qualifiers": claim.get("qualifiers", [])})
    mappings.extend([
        {"claim_id": None, "source_ids": spec["question"].get("source_ids", []), "element_ids": ["question-text"], "role": "research_question"},
        {"claim_id": None, "source_ids": spec["method"].get("source_ids", []), "element_ids": [f"method-step-{i}" for i in range(1, len(spec["method"]["steps"]) + 1)], "role": "schematic_method"},
        {"claim_id": spec.get("primary_claim_id"), "source_ids": spec["conclusion"].get("source_ids", []),
         "element_ids": ["conclusion-text"] + (["conclusion-qualifiers"] if spec["conclusion"].get("qualifiers") else []),
         "role": "qualified_conclusion"},
    ])
    limitations = list(spec.get("limitations", []))
    limitations.append("Automated geometry and file checks do not replace author verification of source extraction and causal interpretation.")
    return evidence, {"mappings": mappings}, limitations


def validate_files(svg_path: Path, spec: dict, png_path: Path | None = None,
                   pdf_path: Path | None = None, thumb_path: Path | None = None,
                   require_semantic_layers: bool = True) -> dict:
    checks = []

    def add(name: str, status: str, detail: str) -> None:
        checks.append({"name": name, "status": status, "detail": detail})

    try:
        root = safe_xml(svg_path.read_bytes())
        add("svg_parse_security", "pass", "SVG parsed; IDs unique; no scripts, entities, event handlers, or external URLs")
    except Exception as exc:
        add("svg_parse_security", "fail", str(exc))
        return {"status": "failed", "checks": checks}
    layer_ids = {element.get("id") for element in root.iter() if element.get("id")}
    missing_layers = [f"layer-{layer}" for layer in LAYERS if f"layer-{layer}" not in layer_ids]
    if missing_layers and require_semantic_layers:
        add("editable_layers", "fail", "Missing: " + ", ".join(missing_layers))
    elif missing_layers:
        add("editable_layers", "warn", "Original SVG structure preserved; preset semantic layers absent: " + ", ".join(missing_layers))
    else:
        add("editable_layers", "pass", "Six semantic layers present")
    text_nodes = [element for element in root.iter() if element.tag == N("text")]
    add("selectable_text", "pass" if text_nodes else "fail", f"{len(text_nodes)} text elements; text is not flattened into a page image")
    sizes = []
    for node in text_nodes:
        try:
            sizes.append(float(node.get("font-size", "0").replace("px", "")))
        except ValueError:
            pass
    minimum = min(sizes) if sizes else 0
    ratio = float(spec["canvas"].get("thumbnail_width", 600)) / float(spec["canvas"]["width"])
    font_status = "pass" if minimum >= 12 else ("fail" if require_semantic_layers else "warn")
    add("font_target", font_status, f"Minimum declared font size: {minimum:.2f} user units")
    thumbnail_equivalent = minimum * ratio
    add("font_thumbnail", "pass" if thumbnail_equivalent >= 5.5 else "warn",
        f"Minimum thumbnail-equivalent font size: {thumbnail_equivalent:.2f}px at declared thumbnail width")
    boxes = []
    for node in root.iter():
        if node.get("data-layout-box"):
            boxes.append((node.get("id"), [float(v) for v in node.get("data-layout-box").split(",")]))
    overlaps = []
    for index, (first_id, a) in enumerate(boxes):
        for second_id, b in boxes[index + 1:]:
            iw = max(0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]))
            ih = max(0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))
            if iw > 1 and ih > 1:
                overlaps.append(f"{first_id}/{second_id}")
    add("panel_overlap", "fail" if overlaps else "pass", ", ".join(overlaps) if overlaps else "No panel overlaps detected")
    try:
        validate_spec(spec)
        add("evidence_scale_semantics", "pass", "Claims, sources, group values, comparison direction, units, and axis limits are internally consistent")
    except GAError as exc:
        add("evidence_scale_semantics", "fail", str(exc))
    if png_path:
        try:
            from PIL import Image
            with Image.open(png_path) as image:
                image.load()
                expected = (int(round(float(spec["canvas"]["width"]))), int(round(float(spec["canvas"]["height"]))))
                add("png_reopen_dimensions", "pass" if image.size == expected else "fail", f"Decoded PNG dimensions: {image.size}; expected {expected}")
                extrema = image.convert("RGB").getextrema()
                add("png_nonblank", "pass" if any(low != high for low, high in extrema) else "fail", f"RGB channel extrema: {extrema}")
        except Exception as exc:
            add("png_reopen_dimensions", "fail", f"PNG could not be decoded: {exc}")
    if thumb_path:
        try:
            from PIL import Image
            with Image.open(thumb_path) as image:
                image.load()
                add("thumbnail_reopen", "pass" if image.width == int(spec["canvas"].get("thumbnail_width", 600)) else "fail",
                    f"Decoded thumbnail dimensions: {image.size}")
        except Exception as exc:
            add("thumbnail_reopen", "fail", f"Thumbnail could not be decoded: {exc}")
    if pdf_path:
        try:
            payload = pdf_path.read_bytes()
            valid = payload.startswith(b"%PDF-") and b"%%EOF" in payload[-2048:]
            add("pdf_signature", "pass" if valid else "fail", f"PDF bytes: {len(payload)}; header and EOF checked")
            try:
                import pymupdf
                with pymupdf.open(pdf_path) as document:
                    add("pdf_reopen", "pass" if document.page_count == 1 else "fail",
                        f"PyMuPDF parsed {document.page_count} page(s); page size {document[0].rect}")
            except ImportError:
                add("pdf_reopen", "skipped", "PyMuPDF unavailable; PDF parser-level page check not performed")
            except Exception as exc:
                add("pdf_reopen", "fail", f"PyMuPDF could not parse PDF: {exc}")
        except Exception as exc:
            add("pdf_signature", "fail", f"PDF could not be read: {exc}")
    failures = [check for check in checks if check["status"] == "fail"]
    return {"status": "failed" if failures else "passed_with_warnings" if any(c["status"] == "warn" for c in checks) else "passed",
            "checks": checks, "visual_review": "required; automated checks cannot prove semantic readability at thumbnail size"}


def render_document(spec: dict, output_dir: Path) -> dict:
    output_dir.mkdir(parents=True, exist_ok=True)
    root = build_svg(spec)
    write_json(output_dir / "source_spec.json", spec)
    evidence, mapping, limitations = evidence_and_mapping(spec)
    write_json(output_dir / "claim_evidence.json", evidence)
    write_json(output_dir / "claim_element_map.json", mapping)
    write_json(output_dir / "sources.json", {"sources": spec["sources"]})
    paths = export_all(root, spec, output_dir)
    validation = validate_files(paths["svg"], spec, paths["png"], paths["pdf"], paths["thumbnail"])
    write_json(output_dir / "validation.json", validation)
    outputs = [paths[key] for key in ["svg", "png", "pdf", "thumbnail"]]
    outputs += [output_dir / name for name in ["source_spec.json", "claim_evidence.json", "claim_element_map.json", "sources.json", "validation.json"]]
    manifest = {"version": VERSION, "created_utc": now_iso(), "renderer": paths["renderer"],
                "cairosvg_version": paths["cairosvg_version"], "files": [file_record(path, output_dir) for path in outputs]}
    write_json(output_dir / "export_manifest.json", manifest)
    status = "complete" if validation["status"] in {"passed", "passed_with_warnings"} else "failed"
    result = {"case_id": spec.get("case_id"), "output_contract": copy.deepcopy(spec.get("output_contract", {})),
              "status": status, "primary_result": spec.get("primary_claim_id"),
              "files": [file_record(path, output_dir) for path in outputs + [output_dir / "export_manifest.json"]],
              "sources": spec["sources"], "limitations": limitations + [c["detail"] for c in validation["checks"] if c["status"] in {"warn", "skipped"}],
              "changes": [{"type": "create", "reason": "Rendered from the evidence-mapped source specification"}],
              "checks": validation, "version": VERSION}
    write_json(output_dir / "result.json", result)
    if status != "complete":
        raise GAError("Output validation failed; see validation.json and result.json")
    return result


def replace_text(node: ET.Element, text: str) -> None:
    x = float(node.get("x", "0"))
    y = float(node.get("y", "0"))
    width = float(node.get("data-max-width", "300"))
    size = float(node.get("font-size", "16"))
    max_lines = int(node.get("data-max-lines", "4"))
    leading = float(node.get("data-line-height", str(size * 1.35)))
    lines = wrap_lines(require_text(text, "patch text"), size, width)
    if len(lines) > max_lines:
        raise GAError(f"Patched text {node.get('id')} needs {len(lines)} lines; maximum is {max_lines}")
    for child in list(node):
        node.remove(child)
    node.text = None
    for index, line in enumerate(lines):
        tspan = ET.SubElement(node, N("tspan"), {"x": f"{x:.2f}", "dy": "0" if index == 0 else f"{leading:.2f}"})
        tspan.text = line


def index_ids(root: ET.Element) -> dict:
    return {element.get("id"): element for element in root.iter() if element.get("id")}


def patch_document(original_svg: Path, spec: dict, patch: dict, output_dir: Path) -> dict:
    original_hash = sha256(original_svg)
    root = safe_xml(original_svg.read_bytes())
    patched_spec = copy.deepcopy(spec)
    before = {element_id: ET.tostring(element) for element_id, element in index_ids(root).items()}
    operations = patch.get("operations")
    if not isinstance(operations, list) or not operations:
        raise GAError("patch.operations must be a non-empty list")
    changed = set()
    change_records = []
    allowed_attributes = {"fill", "stroke", "stroke-width", "opacity", "transform", "x", "y", "x1", "x2", "y1", "y2", "width", "height", "d"}
    for index, operation in enumerate(operations):
        op = operation.get("op")
        reason = require_text(operation.get("reason"), f"operation {index}.reason")
        source_id = operation.get("source_id")
        if source_id and source_id not in {source["id"] for source in patched_spec["sources"]}:
            raise GAError(f"Operation {index} cites unknown source {source_id}")
        if op == "set_text":
            element_id = require_text(operation.get("id"), f"operation {index}.id")
            nodes = index_ids(root)
            if element_id not in nodes or nodes[element_id].tag != N("text"):
                raise GAError(f"set_text target is not a declared text ID: {element_id}")
            new_text = require_text(operation.get("value"), f"operation {index}.value")
            replace_text(nodes[element_id], new_text)
            changed.add(element_id)
            if element_id == "question-text":
                patched_spec["question"]["text"] = new_text
            elif element_id == "primary-claim-text":
                primary = next(claim for claim in patched_spec["claims"] if claim["id"] == patched_spec["primary_claim_id"])
                primary["statement"] = new_text
            elif element_id == "conclusion-text":
                patched_spec["conclusion"]["text"] = new_text
            method_match = re.fullmatch(r"method-step-(\d+)-text", element_id)
            if method_match:
                patched_spec["method"]["steps"][int(method_match.group(1)) - 1]["label"] = new_text
            label_match = re.fullmatch(r"bar-(.+)-label", element_id)
            legend_match = re.fullmatch(r"legend-(.+)", element_id)
            if label_match or legend_match:
                group_id = (label_match or legend_match).group(1)
                group = group_map(patched_spec).get(group_id)
                if group is None:
                    raise GAError(f"Text target does not map to a declared group: {element_id}")
                group["label"] = new_text
                linked_id = f"legend-{group_id}" if label_match else f"bar-{group_id}-label"
                replace_text(nodes[linked_id], new_text)
                changed.add(linked_id)
            if source_id:
                if element_id == "question-text" and source_id not in patched_spec["question"].setdefault("source_ids", []):
                    patched_spec["question"]["source_ids"].append(source_id)
                if element_id == "primary-claim-text":
                    primary["evidence"]["source_id"] = source_id
                    primary["evidence"]["locator"] = require_text(operation.get("locator"), "operation locator")
        elif op == "set_attributes":
            element_id = require_text(operation.get("id"), f"operation {index}.id")
            nodes = index_ids(root)
            if element_id not in nodes:
                raise GAError(f"Unknown attribute target: {element_id}")
            attributes = operation.get("attributes") or {}
            if not attributes or any(key not in allowed_attributes for key in attributes):
                raise GAError("Attribute patch is empty or outside the safe attribute whitelist")
            for key, value in attributes.items():
                nodes[element_id].set(key, require_text(str(value), f"attribute {key}"))
            changed.add(element_id)
            color_match = re.fullmatch(r"bar-(.+)-rect", element_id) or re.fullmatch(r"legend-(.+)-swatch", element_id)
            if color_match and "fill" in attributes:
                group_id = color_match.group(1)
                group = group_map(patched_spec).get(group_id)
                if group is None:
                    raise GAError(f"Color target does not map to a declared group: {element_id}")
                color = require_text(str(attributes["fill"]), "fill")
                if not re.fullmatch(r"#[0-9A-Fa-f]{6}", color):
                    raise GAError("Group color patch must use #RRGGBB")
                group["color"] = color
                for linked_id in [f"bar-{group_id}-rect", f"legend-{group_id}-swatch"]:
                    nodes[linked_id].set("fill", color)
                    changed.add(linked_id)
        elif op == "set_bar_value":
            group_id = require_text(operation.get("group_id"), f"operation {index}.group_id")
            groups = group_map(patched_spec)
            if group_id not in groups:
                raise GAError(f"Unknown bar group: {group_id}")
            group = groups[group_id]
            value = finite(operation.get("value"), f"operation {index}.value")
            if "error" in operation:
                group["error"] = finite(operation["error"], f"operation {index}.error")
            group["value"] = value
            group["value_label"]=number_label(value,patched_spec["result"]["unit"])
            if "value_label" in operation:
                group["value_label"] = require_text(operation["value_label"], "value_label")
            nodes = index_ids(root)
            rect = nodes.get(f"bar-{group_id}-rect")
            if rect is None:
                raise GAError(f"Bar rectangle not found for group {group_id}")
            axis = patched_spec["result"]["y_axis"]
            y_min, y_max = float(axis["min"]), float(axis["max"])
            plot_y = float(rect.get("data-plot-y"))
            plot_height = float(rect.get("data-plot-height"))
            if value - group.get("error", 0) < y_min or value + group.get("error", 0) > y_max:
                raise GAError("Patched bar/error exceeds original scale; rescaling is intentionally not implicit")
            zero_y = plot_y + plot_height - (0 - y_min) / (y_max - y_min) * plot_height
            value_y = plot_y + plot_height - (value - y_min) / (y_max - y_min) * plot_height
            rect.set("y", f"{min(value_y, zero_y):.2f}")
            rect.set("height", f"{max(0.5, abs(zero_y - value_y)):.2f}")
            value_node = nodes.get(f"bar-{group_id}-value")
            value_node.set("y", f"{value_y - 9 if value >= 0 else value_y + 18:.2f}")
            replace_text(value_node, group.get("value_label", number_label(value, patched_spec["result"]["unit"])))
            changed.update({f"bar-{group_id}-rect", f"bar-{group_id}-value"})
            if "error" in group:
                error = float(group["error"])
                low_y = plot_y + plot_height - (value - error - y_min) / (y_max - y_min) * plot_height
                high_y = plot_y + plot_height - (value + error - y_min) / (y_max - y_min) * plot_height
                for suffix, low, high in [("", low_y, high_y), ("-low", low_y, low_y), ("-high", high_y, high_y)]:
                    line_id = f"bar-{group_id}-error{suffix}"
                    if line_id in nodes:
                        nodes[line_id].set("y1", f"{low:.2f}")
                        nodes[line_id].set("y2", f"{high:.2f}")
                        changed.add(line_id)
            primary = next(claim for claim in patched_spec["claims"] if claim["id"] == patched_spec["primary_claim_id"])
            if operation.get("comparison") is not None:
                primary["comparison"] = operation["comparison"]
                primary["direction"] = operation.get("direction", primary.get("direction"))
            if operation.get("claim_statement"):
                primary["statement"] = require_text(operation["claim_statement"], "claim_statement")
                replace_text(nodes["primary-claim-text"], primary["statement"])
                changed.add("primary-claim-text")
            if source_id:
                primary["evidence"]["source_id"] = source_id
                primary["evidence"]["locator"] = require_text(operation.get("locator"), "operation locator")
        elif op == "set_conclusion":
            patched_spec["conclusion"]["text"] = require_text(operation.get("value"), "conclusion")
            nodes = index_ids(root)
            replace_text(nodes["conclusion-text"], patched_spec["conclusion"]["text"])
            changed.add("conclusion-text")
        else:
            raise GAError(f"Unsupported patch operation: {op}")
        change_records.append({"index": index, "operation": op, "reason": reason,
                               "source_id": source_id, "locator": operation.get("locator")})
    validate_spec(patched_spec)
    after_nodes = index_ids(root)
    parent_map = {child: parent for parent in root.iter() for child in parent}
    authorized_containers = set()
    for element_id in changed:
        parent = parent_map.get(after_nodes[element_id])
        while parent is not None:
            if parent.get("id"):
                authorized_containers.add(parent.get("id"))
            parent = parent_map.get(parent)
    unchanged = 0
    for element_id, fingerprint in before.items():
        if element_id in changed or element_id in authorized_containers:
            continue
        if element_id not in after_nodes or ET.tostring(after_nodes[element_id]) != fingerprint:
            raise GAError(f"Unauthorized change detected outside patch targets: {element_id}")
        unchanged += 1
    if sha256(original_svg) != original_hash:
        raise GAError("Original SVG hash changed during patch")
    output_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(original_svg, output_dir / "original.svg")
    write_json(output_dir / "original_spec.json", spec)
    write_json(output_dir / "patch.json", patch)
    result = render_document_from_root(root, patched_spec, output_dir)
    report = {"original_sha256": original_hash, "patched_sha256": sha256(output_dir / "graphical_abstract.svg"),
              "changed_element_ids": sorted(changed), "authorized_container_ids": sorted(authorized_containers),
              "unchanged_verified_elements": unchanged,
              "unchanged_scope": "All pre-existing identified elements except changed IDs and their ancestor containers have identical XML subtree fingerprints.",
              "rollback": "Use original.svg and original_spec.json; patch.json is the only authorized change set.",
              "operations": change_records}
    write_json(output_dir / "patch_report.json", report)
    result["changes"] = change_records
    existing_names = {record["path"] for record in result["files"]}
    for name in ["original.svg", "original_spec.json", "patch.json", "patch_report.json", "export_manifest.json"]:
        if name not in existing_names:
            result["files"].append(file_record(output_dir / name, output_dir))
    write_json(output_dir / "result.json", result)
    return result


def render_document_from_root(root: ET.Element, spec: dict, output_dir: Path) -> dict:
    write_json(output_dir / "source_spec.json", spec)
    evidence, mapping, limitations = evidence_and_mapping(spec)
    write_json(output_dir / "claim_evidence.json", evidence)
    write_json(output_dir / "claim_element_map.json", mapping)
    write_json(output_dir / "sources.json", {"sources": spec["sources"]})
    paths = export_all(root, spec, output_dir)
    validation = validate_files(paths["svg"], spec, paths["png"], paths["pdf"], paths["thumbnail"],
                                require_semantic_layers=False)
    write_json(output_dir / "validation.json", validation)
    outputs = [paths[key] for key in ["svg", "png", "pdf", "thumbnail"]]
    outputs += [output_dir / name for name in ["source_spec.json", "claim_evidence.json", "claim_element_map.json", "sources.json", "validation.json"]]
    limitations += [check["detail"] for check in validation["checks"] if check["status"] in {"warn", "skipped"}]
    manifest = {"version": VERSION, "created_utc": now_iso(), "renderer": paths["renderer"],
                "cairosvg_version": paths["cairosvg_version"], "files": [file_record(path, output_dir) for path in outputs]}
    write_json(output_dir / "export_manifest.json", manifest)
    result = {"case_id": spec.get("case_id"), "output_contract": copy.deepcopy(spec.get("output_contract", {})),
              "status": "complete" if not validation["status"] == "failed" else "failed",
              "primary_result": spec.get("primary_claim_id"), "files": [file_record(path, output_dir) for path in outputs],
              "sources": spec["sources"], "limitations": limitations,
              "changes": [], "checks": validation, "version": VERSION}
    write_json(output_dir / "result.json", result)
    if result["status"] != "complete":
        raise GAError("Patched output validation failed")
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    render_parser = subparsers.add_parser("render")
    render_parser.add_argument("spec", type=Path)
    render_parser.add_argument("--output-dir", type=Path, required=True)
    patch_parser = subparsers.add_parser("patch")
    patch_parser.add_argument("svg", type=Path)
    patch_parser.add_argument("--spec", type=Path, required=True)
    patch_parser.add_argument("--patch", type=Path, required=True)
    patch_parser.add_argument("--output-dir", type=Path, required=True)
    validate_parser = subparsers.add_parser("validate")
    validate_parser.add_argument("svg", type=Path)
    validate_parser.add_argument("--spec", type=Path, required=True)
    validate_parser.add_argument("--png", type=Path)
    validate_parser.add_argument("--pdf", type=Path)
    validate_parser.add_argument("--thumbnail", type=Path)
    validate_parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "render":
            result = render_document(read_json(args.spec), args.output_dir)
        elif args.command == "patch":
            result = patch_document(args.svg, read_json(args.spec), read_json(args.patch), args.output_dir)
        else:
            report = validate_files(args.svg, read_json(args.spec), args.png, args.pdf, args.thumbnail)
            write_json(args.report, report)
            if report["status"] == "failed":
                raise GAError("Validation failed; see report")
            result = report
        output_target = getattr(args, "output_dir", None) or args.report
        print(json.dumps({"status": result["status"], "output": str(output_target)}, ensure_ascii=False))
        return 0
    except (GAError, OSError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
