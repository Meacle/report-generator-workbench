"""Schema-driven sample description assembler, smart-linkage evaluator, and Note builder."""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any

MONTH_ABBR = {
    1: "JAN.",
    2: "FEB.",
    3: "MAR.",
    4: "APR.",
    5: "MAY.",
    6: "JUN.",
    7: "JUL.",
    8: "AUG.",
    9: "SEP.",
    10: "OCT.",
    11: "NOV.",
    12: "DEC.",
}


def normalize_inch_quotes(text: str) -> str:
    """Normalize straight double quotes in tire/wheel specs to reference smart quote (”)."""
    return text.replace('"', "\u201d").strip()


def format_sgs_date(raw_date: str) -> str:
    """Convert YYYY-MM-DD (or YYYY/MM/DD) into SGS format like 'MAY. 15, 2026'.
    Preserves already-formatted text as-is.
    """
    val = (raw_date or "").strip()
    if not val:
        return ""
    m = re.match(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})$", val)
    if not m:
        return val
    year, month, day = int(m.group(1)), int(m.group(2)), int(m.group(3))
    try:
        datetime(year, month, day)
    except ValueError:
        return val
    return f"{MONTH_ABBR[month]} {day:02d}, {year}"


def _pluralize_brake(brake_name: str) -> str:
    name = brake_name.strip()
    if name.lower().endswith("brake"):
        return name + "s"
    return name


def _join_natural(items: list[str]) -> str:
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    if len(items) == 2:
        return f"{items[0]} and {items[1]}"
    return ", ".join(items[:-1]) + f" and {items[-1]}"


def _format_brake_list(brakes: list[str], plural: bool = False, lowercase_first: bool = False) -> str:
    formatted = [_pluralize_brake(b) if plural else b.strip() for b in brakes if b and b.strip()]
    if not formatted:
        return ""
    out: list[str] = []
    for idx, item in enumerate(formatted):
        if idx == 0 and not lowercase_first:
            out.append(item)
        else:
            # Keep uppercase letter acronyms like V-type, U-type
            if len(item) >= 2 and item[0].isupper() and item[1] == "-":
                out.append(item)
            else:
                out.append(item[0].lower() + item[1:])
    return _join_natural(out)


def _format_brakes_sentence(front_brakes: list[str], rear_brakes: list[str]) -> str:
    front = [b.strip() for b in (front_brakes or []) if b and b.strip()]
    rear = [b.strip() for b in (rear_brakes or []) if b and b.strip()]

    if not front and not rear:
        return "No brake was equipped."

    # If no front brake, ONLY display rear brake (never mention no brake on front)
    if not front and rear:
        verb = "were" if len(rear) > 1 else "was"
        return f"{_format_brake_list(rear, plural=False)} {verb} equipped on rear."

    if front and not rear:
        verb = "were" if len(front) > 1 else "was"
        return f"{_format_brake_list(front, plural=False)} {verb} equipped on front."

    # Both front and rear equipped
    if [b.lower() for b in front] == [b.lower() for b in rear]:
        return f"{_format_brake_list(front, plural=True)} were equipped on front and rear."

    front_verb = "were" if len(front) > 1 else "was"
    rear_verb = "were" if len(rear) > 1 else "was"
    front_part = f"{_format_brake_list(front, plural=False)} {front_verb} equipped on front"
    rear_part = f"{_format_brake_list(rear, plural=False, lowercase_first=True)} {rear_verb} equipped on rear"
    return f"{front_part}, {rear_part}."


def _format_reflectors_sentence(sample: dict[str, Any]) -> str:
    refl = sample.get("reflectors") or {}
    side_type = sample.get("side_reflector_type", "spoke")
    parts: list[str] = []

    front_c = (refl.get("front") or "").strip()
    if front_c and front_c.lower() != "none":
        parts.append(f"{front_c.lower()} reflector on front")

    rear_c = (refl.get("rear") or "").strip()
    if rear_c and rear_c.lower() != "none":
        parts.append(f"{rear_c.lower()} reflector on rear")

    if side_type == "tire_sidewall":
        parts.append("retroreflective tire sidewalls on wheels")
    elif side_type == "rim":
        parts.append("retroreflective rims on wheels")
    else:
        wheel_c = (refl.get("wheel") or "").strip()
        if wheel_c and wheel_c.lower() != "none":
            if "/" in wheel_c and "front" in wheel_c.lower() and "rear" in wheel_c.lower():
                parts.append("colorless reflector on front wheel, red reflector on rear wheel")
            else:
                parts.append(f"{wheel_c.lower()} reflectors on wheels")

    pedal_c = (refl.get("pedal") or "").strip()
    if pedal_c and pedal_c.lower() != "none":
        parts.append(f"{pedal_c.lower()} reflectors on pedals")

    if not parts:
        return ""

    sentence = ", ".join(parts)
    return sentence[0].upper() + sentence[1:]


def _format_others_sentence(others: dict[str, Any]) -> str:
    if not others:
        return ""
    segments: list[str] = []

    qr_positions: list[str] = []
    if others.get("qr_seat_post"):
        qr_positions.append("seat post")
    if others.get("qr_front"):
        qr_positions.append("front wheel")
    if others.get("qr_rear"):
        qr_positions.append("rear wheel")
    if qr_positions:
        segments.append(f"Quick-released device was equipped on {_join_natural(qr_positions)}.")

    if others.get("training_wheels"):
        segments.append("Training wheels were equipped on rear axis.")

    if others.get("horn_or_bell"):
        segments.append("Horn or bell was equipped on handlebar.")

    lug_positions: list[str] = []
    if others.get("luggage_front"):
        lug_positions.append("front")
    if others.get("luggage_rear"):
        lug_positions.append("rear")
    if lug_positions:
        verb = "were" if len(lug_positions) > 1 else "was"
        noun = "Luggage carriers" if len(lug_positions) > 1 else "Luggage carrier"
        segments.append(f"{noun} {verb} equipped on {_join_natural(lug_positions)}.")

    custom = (others.get("custom") or "").strip()
    if custom:
        if segments and not custom.endswith("."):
            custom = custom + "."
        segments.append(custom)

    return " ".join(segments).strip()


def build_sample_description_lines(sample: dict[str, Any], schema: dict[str, Any] | None = None) -> list[str]:
    """Assemble header/description lines for either `cfr_1512` or `generic` schemas."""
    if schema and schema.get("engine_mode") == "generic":
        return build_generic_header_lines(sample, schema)

    lines: list[str] = []

    # 1. Maximum saddle height
    max_h = str(sample.get("max_saddle_height") or "").strip()
    if max_h:
        if max_h.lower().endswith("mm"):
            lines.append(f"Maximum saddle height: {max_h}")
        else:
            lines.append(f"Maximum saddle height: {max_h} mm")

    # 2. Wheels
    wheels_same = sample.get("wheels_same", True)
    if wheels_same:
        w = normalize_inch_quotes(str(sample.get("wheel_size") or ""))
        if w:
            if w.lower().endswith("wheel") or w.lower().endswith("wheels"):
                lines.append(f"Wheels: {w}")
            else:
                lines.append(f"Wheels: {w} wheels")
    else:
        wf = normalize_inch_quotes(str(sample.get("wheel_front") or ""))
        wr = normalize_inch_quotes(str(sample.get("wheel_rear") or ""))
        w_parts: list[str] = []
        if wf:
            w_parts.append(f"Front: {wf}" if wf.lower().endswith("wheel") else f"Front: {wf} wheel")
        if wr:
            w_parts.append(f"Rear: {wr}" if wr.lower().endswith("wheel") else f"Rear: {wr} wheel")
        if w_parts:
            lines.append("Wheels: " + ", ".join(w_parts))

    # 3. Speed
    speed_mode = (sample.get("speed_mode") or "multi").strip().lower()
    speed_count = str(sample.get("speed_count") or "").strip()
    if speed_mode == "single" or speed_count == "1":
        lines.append("Speed: Single speed")
    elif speed_count:
        if "speed" in speed_count.lower():
            lines.append(f"Speed: {speed_count}")
        else:
            lines.append(f"Speed: {speed_count} speeds")

    # 4. Fork & Frame
    fork = (sample.get("fork") or "").strip()
    if fork:
        lines.append(f"Fork: {fork}")
    frame = (sample.get("frame") or "").strip()
    if frame:
        lines.append(f"Frame: {frame}")

    # 5. Brakes
    brakes_text = _format_brakes_sentence(
        sample.get("front_brakes") or [],
        sample.get("rear_brakes") or [],
    )
    if brakes_text:
        lines.append(f"Brakes: {brakes_text}")

    # 6. Reflectors (omitted cleanly if all None/empty)
    reflectors_text = _format_reflectors_sentence(sample)
    if reflectors_text:
        lines.append(f"Reflectors: {reflectors_text}")

    # 7. Others (completely omitted if nothing selected and custom is empty)
    others_text = _format_others_sentence(sample.get("others") or {})
    if others_text:
        lines.append(f"Others: {others_text}")

    return lines


def build_generic_header_lines(sample: dict[str, Any], schema: dict[str, Any]) -> list[str]:
    """Assemble declarative header parameter lines (e.g. EN ISO 20957 a)~e)) from schema."""
    lines: list[str] = []
    for field in schema.get("header_fields") or []:
        key = field["key"]
        raw = sample.get(key)
        val = str(raw if raw is not None else field.get("default", "")).strip()
        if not val and field.get("optional"):
            continue
        if not val:
            continue
        tmpl = field.get("template") or f"{field.get('label', key)}: {{value}}"
        lines.append(tmpl.replace("{value}", val))

    footer = (schema.get("header_footer_line") or "").strip()
    if footer:
        lines.append(footer)
    return lines


def format_clause_result(
    entry: Any,
    default: str = "",
    note_count: int = 1,
    see_note_format: str = "{base} ({note})",
) -> str:
    """Format a clause rating + independent `see_note` modifier (+ optional `note_ref`) into report text."""
    if isinstance(entry, dict):
        base = str(entry.get("result") or "").strip()
        see_note = bool(entry.get("see_note", False))
        if base == "See Note":
            base = ""
            see_note = True

        note_label = "See Note"
        if see_note and note_count >= 2:
            raw_ref = entry.get("note_ref")
            try:
                ref_num = int(raw_ref) if raw_ref is not None else 1
            except (TypeError, ValueError):
                ref_num = 1
            if ref_num < 1 or ref_num > note_count:
                ref_num = 1
            note_label = f"See Note {ref_num}"

        if base and see_note:
            return see_note_format.format(base=base, note=note_label)
        if see_note:
            return note_label
        if base:
            return base
        return default
    if entry is not None:
        txt = str(entry).strip()
        return txt if txt else default
    return default


def build_note_items(sample: dict[str, Any], schema: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Return structured Note items (1, 2, 3...) for preview, UI picker, and Word export."""
    items: list[dict[str, Any]] = []

    raw_reports = sample.get("reflector_reports") or []
    valid_reports = []
    for item in raw_reports:
        r_no = str(item.get("report_no") or "").strip()
        r_date = format_sgs_date(str(item.get("date") or ""))
        r_issuer = str(item.get("issued_by") or "").strip()
        if r_no:
            segs = [f"Report No.: {r_no}"]
            if r_date:
                segs.append(f"Date: {r_date}")
            if r_issuer:
                segs.append(f"Issued by: {r_issuer}")
            valid_reports.append(", ".join(segs))

    if valid_reports:
        items.append({
            "index": len(items) + 1,
            "kind": "reflector",
            "short_label": "反光片测试报告",
            "lines": [
                "Reflector test reports were submitted by clients at time of testing; ",
                "(" + "; ".join(valid_reports) + ").",
            ],
        })

    artwork = sample.get("artwork")
    art_options = (schema or {}).get("artwork_options")
    art_items: list[str] = []
    if isinstance(artwork, dict):
        if art_options:
            for opt in art_options:
                if artwork.get(opt["key"]):
                    art_items.append(opt.get("en") or opt["key"])
        else:
            if artwork.get("instructions"):
                art_items.append("instructions")
            if artwork.get("labels"):
                art_items.append("labels")
            if artwork.get("package"):
                art_items.append("package")
    elif sample.get("artwork_only"):
        art_items = ["instructions", "labels", "package"]

    if art_items:
        use_plural = bool((schema or {}).get("artwork_plural_verb", False))
        verb = "were" if (use_plural and len(art_items) >= 2) else "was"
        art_text = f"Only artwork of {_join_natural(art_items)} {verb} provided."
        items.append({
            "index": len(items) + 1,
            "kind": "artwork",
            "short_label": f"图稿 ({', '.join(art_items)})",
            "lines": [art_text],
        })

    extra = str(sample.get("additional_notes") or "").strip()
    if extra:
        for line in extra.splitlines():
            clean = line.strip()
            if not clean:
                continue
            items.append({
                "index": len(items) + 1,
                "kind": "additional",
                "short_label": clean[:24] + ("..." if len(clean) > 24 else ""),
                "lines": [clean],
            })

    return items


def build_note_paragraphs(sample: dict[str, Any], schema: dict[str, Any] | None = None) -> list[str]:
    """Build exact bottom Note paragraphs.

    - 1 item:  `Note: <line1>`, `<line2...>`
    - 2+ items: `Note:`, `1.\t<line1>`, `<line2...>`, `2.\t<line1>`, ...
    """
    items = build_note_items(sample, schema=schema)
    if not items:
        return []

    if len(items) == 1:
        first_lines = items[0]["lines"]
        return [f"Note: {first_lines[0]}", *first_lines[1:]]

    paragraphs: list[str] = ["Note:"]
    for item in items:
        lines = item["lines"]
        paragraphs.append(f"{item['index']}.\t{lines[0]}")
        paragraphs.extend(lines[1:])
    return paragraphs


def _get_nested(data: dict[str, Any], path: str) -> Any:
    cur: Any = data
    for key in path.split("."):
        if isinstance(cur, dict):
            cur = cur.get(key)
        else:
            return None
    return cur


def _compute_flags(sample: dict[str, Any], schema: dict[str, Any]) -> dict[str, Any]:
    brake_meta = {
        b["value"].lower(): b
        for b in (schema.get("options", {}).get("brake_types") or [])
    }
    all_brakes = [
        b.strip().lower()
        for b in ((sample.get("front_brakes") or []) + (sample.get("rear_brakes") or []))
        if b and b.strip()
    ]
    has_handbrake = any(brake_meta.get(b, {}).get("is_handbrake", False) for b in all_brakes)
    has_rim_brake = any(brake_meta.get(b, {}).get("is_rim", False) for b in all_brakes)
    has_footbrake = any(brake_meta.get(b, {}).get("is_footbrake", False) for b in all_brakes)
    others = sample.get("others") or {}
    has_wheel_qr = bool(others.get("qr_front") or others.get("qr_rear"))
    valid_reports = [r for r in (sample.get("reflector_reports") or []) if str(r.get("report_no") or "").strip()]
    artwork = sample.get("artwork")
    has_any_artwork = bool(
        (isinstance(artwork, dict) and any(artwork.values()))
        or sample.get("artwork_only")
    )

    return {
        "has_handbrake": has_handbrake,
        "has_rim_brake": has_rim_brake,
        "has_footbrake": has_footbrake,
        "has_combo_brake": has_handbrake and has_footbrake,
        "has_wheel_qr": has_wheel_qr,
        "has_reflector_reports": len(valid_reports) > 0,
        "has_any_artwork": has_any_artwork,
    }


def _match_condition(cond: dict[str, Any], sample: dict[str, Any], computed: dict[str, Any]) -> bool:
    if "all" in cond:
        return all(_match_condition(sub, sample, computed) for sub in cond["all"])
    if "any" in cond:
        return any(_match_condition(sub, sample, computed) for sub in cond["any"])

    if "computed" in cond:
        actual = computed.get(cond["computed"])
    elif "field" in cond:
        actual = _get_nested(sample, cond["field"])
    else:
        return False

    if "eq" in cond:
        return actual == cond["eq"]
    if "neq" in cond:
        return actual != cond["neq"]
    return False


def evaluate_linkage(sample: dict[str, Any], schema: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Evaluate Plan A baseline + declarative linkage rules from schema.

    Returns mapping `{clause: {"result": str, "reason": str, "auto": bool, "linked": bool}}`.
    """
    results: dict[str, dict[str, Any]] = {}
    for row in schema.get("rows", []):
        if row["row_type"] == "info":
            results[row["clause"]] = {
                "result": row.get("default_result", "-"),
                "see_note": False,
                "note_ref": None,
                "reason": "标准说明条款",
                "auto": False,
                "linked": False,
            }
        elif row["row_type"] == "clause":
            results[row["clause"]] = {
                "result": row.get("default_result", "Pass"),
                "see_note": False,
                "note_ref": None,
                "reason": "默认预设 Pass",
                "auto": True,
                "linked": False,
            }

    computed = _compute_flags(sample, schema)

    for rule in schema.get("linkage_rules", []):
        if _match_condition(rule.get("when", {}), sample, computed):
            reason = rule.get("description", rule.get("id", ""))
            for clause, target_result in (rule.get("set") or {}).items():
                if clause in results:
                    if target_result == "See Note":
                        results[clause] = {
                            "result": "",
                            "see_note": True,
                            "note_ref": 1,
                            "reason": reason,
                            "auto": True,
                            "linked": True,
                        }
                    else:
                        results[clause] = {
                            "result": target_result,
                            "see_note": False,
                            "note_ref": None,
                            "reason": reason,
                            "auto": True,
                            "linked": True,
                        }
            for clause, flag in (rule.get("set_see_note") or {}).items():
                if clause in results:
                    results[clause]["see_note"] = bool(flag)
                    results[clause]["linked"] = True
                    results[clause]["reason"] = reason

    return results


def suggest_bike_type(max_saddle_height: str | int | float | None) -> str | None:
    """16 CFR 1512.2(b): sidewalk bicycle has max seat height <= 635 mm (25 in)."""
    try:
        val = float(str(max_saddle_height or "").strip())
    except ValueError:
        return None
    if val <= 0:
        return None
    return "sidewalk" if val <= 635.0 else "adult"
