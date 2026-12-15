"""Deterministic reference-report splitter, XML master slicer, and AI/offline schema importer."""
from __future__ import annotations

import copy
import io
import json
import re
import zipfile
from pathlib import Path
from typing import Any
from lxml import etree

from app.llm_client import chat_json
from app.schema_loader import sanitize_schema_id

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
NS = {"w": W}

END_MARKERS = (
    "Photo Appendix",
    "Test Part Description",
    "Result/Rating/Record Key",
    "General Report Note",
)

TITLE_RE = re.compile(r"^(\d+)\.\s+(.+)$")


def _txt(el: etree._Element) -> str:
    return "".join(el.itertext())


def _is_standard_heading(el: etree._Element) -> tuple[str, str] | None:
    """Detect numbered bold+underlined standard title like `1. Stationary Training Equipment...`."""
    if etree.QName(el).localname != "p":
        return None
    text = _txt(el).strip()
    m = TITLE_RE.match(text)
    if not m:
        return None
    has_b = el.find(".//w:r/w:rPr/w:b", NS) is not None or el.find("w:pPr/w:rPr/w:b", NS) is not None
    has_u = el.find(".//w:r/w:rPr/w:u", NS) is not None or el.find("w:pPr/w:rPr/w:u", NS) is not None
    if has_b and has_u:
        return m.group(1), m.group(2).strip()
    return None


def _extract_code_and_short(full_title: str) -> tuple[str, str]:
    """Extract standard code from trailing parentheses like `(EN ISO 20957-1:2024)`."""
    parens = re.findall(r"\(([^()]+)\)", full_title)
    code = parens[-1].strip() if parens else full_title[:32].strip()
    # Build compact short_code for multi-standard filenames: e.g. `20957-1`, `16CFR1512`
    m_iso = re.search(r"(?:ISO|EN|IEC|ASTM|GB)\s*([0-9]+(?:-[0-9]+)?)", code, re.IGNORECASE)
    if m_iso:
        short = m_iso.group(1)
    else:
        short = re.sub(r"[^A-Za-z0-9-]+", "", code)[:16] or "STD"
    return code, short


def scan_reference_report(docx_bytes: bytes) -> dict[str, Any]:
    """Deterministically scan `Test Results:` in a reference .docx and split into independent blocks."""
    with zipfile.ZipFile(io.BytesIO(docx_bytes), "r") as z:
        doc = etree.fromstring(z.read("word/document.xml"))

    body = doc.find("w:body", NS)
    if body is None:
        raise ValueError("无效的 Word 文档：缺少 w:body")
    children = list(body)

    start_idx = None
    end_idx = len(children)
    for i, ch in enumerate(children):
        t = _txt(ch).strip()
        if start_idx is None and "Test Results:" in t:
            start_idx = i + 1
            continue
        if start_idx is not None and any(mk in t for mk in END_MARKERS):
            end_idx = i
            break

    if start_idx is None:
        # Fallback: scan entire body if Test Results: header is absent
        start_idx = 0

    heading_indices: list[tuple[int, str, str]] = []
    for i in range(start_idx, end_idx):
        parsed = _is_standard_heading(children[i])
        if parsed is not None:
            heading_indices.append((i, parsed[0], parsed[1]))

    if not heading_indices:
        raise ValueError("未在参考报告的 Test Results 区域识别到标准标题（需为带编号加粗下划线格式，如 1. ...）。")

    blocks: list[dict[str, Any]] = []
    for b_idx, (h_idx, sec_no, full_title) in enumerate(heading_indices):
        block_start = h_idx
        # If first block has `Details of Sample Description:` directly before title, include it
        if b_idx == 0:
            for j in range(start_idx, h_idx):
                if "Details of Sample Description" in _txt(children[j]):
                    block_start = j
                    break

        next_limit = heading_indices[b_idx + 1][0] if b_idx + 1 < len(heading_indices) else end_idx
        # Trim trailing empty or page-break-only paragraphs
        block_end = next_limit
        while block_end > h_idx + 1:
            tail = children[block_end - 1]
            if etree.QName(tail).localname == "p" and not _txt(tail).strip():
                block_end -= 1
            else:
                break

        # Locate the clause table inside [block_start, block_end)
        tbl_idx = None
        for i in range(block_start, block_end):
            if etree.QName(children[i]).localname == "tbl":
                tbl_idx = i
                break
        if tbl_idx is None:
            continue

        header_position = "before_title" if block_start < h_idx else "after_title"
        if header_position == "before_title":
            hdr_ps = [children[i] for i in range(block_start + 1, h_idx) if etree.QName(children[i]).localname == "p"]
        else:
            hdr_ps = [children[i] for i in range(h_idx + 1, tbl_idx) if etree.QName(children[i]).localname == "p"]

        header_lines = [_txt(p).strip() for p in hdr_ps if _txt(p).strip()]
        uses_num_list = any(p.find("w:pPr/w:numPr", NS) is not None for p in hdr_ps)

        # Parse table rows
        tbl = children[tbl_idx]
        tr_list = tbl.findall("w:tr", NS)
        rows: list[dict[str, Any]] = []
        observed_results: list[str] = []
        current_group = ""
        for r_idx, tr in enumerate(tr_list):
            if r_idx == 0:
                continue
            tcs = tr.findall("w:tc", NS)
            if len(tcs) == 1:
                g_txt = _txt(tcs[0]).strip()
                current_group = g_txt
                rows.append({
                    "row_index": r_idx,
                    "row_type": "group",
                    "clause": "",
                    "description": g_txt,
                    "cn_hint": "",
                    "group": current_group,
                    "default_result": "",
                })
            elif len(tcs) == 2:
                # 2-column merged read-only row (e.g. `5.1 | General` with gridSpan=2, no Result cell)
                rows.append({
                    "row_index": r_idx,
                    "row_type": "readonly",
                    "clause": _txt(tcs[0]).strip(),
                    "description": _txt(tcs[1]).strip(),
                    "cn_hint": "",
                    "group": current_group,
                    "default_result": "",
                })
            elif len(tcs) >= 3:
                c_txt = _txt(tcs[0]).strip()
                d_txt = _txt(tcs[1]).strip()
                r_txt = _txt(tcs[2]).strip()
                if r_txt:
                    observed_results.append(r_txt)
                is_info = r_txt == "-"
                rows.append({
                    "row_index": r_idx,
                    "row_type": "info" if is_info else "clause",
                    "clause": c_txt,
                    "description": d_txt,
                    "cn_hint": "",
                    "group": current_group,
                    "default_result": "-" if is_info else "Pass",
                    "reference_result": r_txt,
                })

        note_lines = [
            _txt(children[i]).strip()
            for i in range(tbl_idx + 1, block_end)
            if etree.QName(children[i]).localname == "p" and _txt(children[i]).strip()
        ]

        code, short_code = _extract_code_and_short(full_title)
        uses_slash_na = any("N/A" in r for r in observed_results)
        has_compact_see_note = any(re.search(r"\w\(See Note", r) for r in observed_results)
        ratings = ["Pass", "Fail", "N/A" if uses_slash_na else "NA", "N/C"]
        if any(r == "-" for r in observed_results):
            ratings.append("-")
        see_note_format = "{base}({note})" if has_compact_see_note else "{base} ({note})"

        blocks.append({
            "block_index": len(blocks),
            "body_start": block_start,
            "title_idx": h_idx,
            "tbl_idx": tbl_idx,
            "body_end": block_end,
            "section_no": sec_no,
            "full_title": full_title,
            "code": code,
            "short_code": short_code,
            "suggested_id": sanitize_schema_id(code),
            "header_position": header_position,
            "uses_num_list": uses_num_list,
            "header_lines": header_lines,
            "note_lines": note_lines,
            "rows": rows,
            "scorable_count": sum(1 for r in rows if r["row_type"] == "clause"),
            "readonly_count": sum(1 for r in rows if r["row_type"] == "readonly"),
            "ratings": ratings,
            "see_note_format": see_note_format,
        })

    return {"blocks": blocks}


def slice_master_docx(docx_bytes: bytes, block_meta: dict[str, Any], output_path: Path) -> dict[str, Any]:
    """Deterministically slice a single independent standard block into a lean XML master .docx."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    b_start = int(block_meta["body_start"])
    b_end = int(block_meta["body_end"])

    with zipfile.ZipFile(io.BytesIO(docx_bytes), "r") as zin:
        doc_xml = etree.fromstring(zin.read("word/document.xml"))
        rels_xml = etree.fromstring(zin.read("word/_rels/document.xml.rels"))
        ct_xml = etree.fromstring(zin.read("[Content_Types].xml"))

        body = doc_xml.find("w:body", NS)
        children = list(body)
        kept = [copy.deepcopy(ch) for ch in children[b_start:b_end]]
        sect_pr = copy.deepcopy(body.find("w:sectPr", NS))

        if sect_pr is not None:
            for tag_name in ("headerReference", "footerReference", "titlePg"):
                for node in list(sect_pr.findall(f"w:{tag_name}", NS)):
                    sect_pr.remove(node)

        for ch in list(body):
            body.remove(ch)
        for ch in kept:
            body.append(ch)
        if sect_pr is not None:
            body.append(sect_pr)

        drop_rel_types = {
            "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image",
            "http://schemas.openxmlformats.org/officeDocument/2006/relationships/header",
            "http://schemas.openxmlformats.org/officeDocument/2006/relationships/footer",
        }
        removed_targets = set()
        for rel in list(rels_xml):
            if rel.get("Type", "") in drop_rel_types:
                rels_xml.remove(rel)
                removed_targets.add(f"word/{rel.get('Target', '').lstrip('/')}")

        for ov in list(ct_xml):
            if etree.QName(ov).localname == "Override":
                if ov.get("PartName", "").lstrip("/") in removed_targets:
                    ct_xml.remove(ov)

        with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                name = item.filename
                if name.startswith("word/media/") or name in removed_targets:
                    continue
                if name.startswith(("word/header", "word/footer", "word/_rels/header", "word/_rels/footer")):
                    continue
                if name == "word/document.xml":
                    zout.writestr(item, etree.tostring(doc_xml, xml_declaration=True, encoding="UTF-8", standalone="yes"))
                elif name == "word/_rels/document.xml.rels":
                    zout.writestr(item, etree.tostring(rels_xml, xml_declaration=True, encoding="UTF-8", standalone="yes"))
                elif name == "[Content_Types].xml":
                    zout.writestr(item, etree.tostring(ct_xml, xml_declaration=True, encoding="UTF-8", standalone="yes"))
                else:
                    zout.writestr(item, zin.read(name))

    return {"output_path": str(output_path), "bytes": output_path.stat().st_size, "elements": len(kept)}


def _parse_header_fields_deterministic(header_lines: list[str], datasheet_text: str = "") -> tuple[list[dict[str, Any]], str]:
    """Turn raw report header lines into structured editable header_fields + optional footer line."""
    fields: list[dict[str, Any]] = []
    footer_line = ""
    ds_lower = (datasheet_text or "").lower()

    for line in header_lines:
        clean = line.strip()
        if clean.lower().startswith("test details shown"):
            footer_line = clean
            continue
        if ":" not in clean:
            continue
        label_part, val_part = clean.split(":", 1)
        label_clean = label_part.strip()
        val_clean = val_part.strip()
        low = label_clean.lower()

        # Normalize well-known shared fields for cross-standard sync
        if "number of tested specimen" in low:
            fields.append({
                "key": "specimen_count",
                "shared_key": "specimen_count",
                "label": "测试样品数量 (Number of Tested Specimen)",
                "type": "text",
                "default": val_clean or "1 piece of sample",
                "template": "Number of Tested Specimen: {value}",
                "optional": False,
            })
        elif "accuracy class" in low:
            fields.append({
                "key": "accuracy_class",
                "shared_key": "accuracy_class",
                "label": "精度等级 (Accuracy Class)",
                "type": "select",
                "options": ["Class A", "Class B", "Class C"],
                "default": val_clean if val_clean in ("Class A", "Class B", "Class C") else "Class C",
                "template": "Accuracy Class: {value}",
                "optional": False,
            })
        elif "usage class" in low:
            fields.append({
                "key": "usage_class",
                "shared_key": "usage_class",
                "label": "使用等级 (Usage class)",
                "type": "select",
                "options": ["Class H", "Class S", "Class I"],
                "default": val_clean if val_clean in ("Class H", "Class S", "Class I") else "Class H",
                "template": "Usage class: {value}",
                "optional": False,
            })
        elif ("user" in low or "use’s" in low or "use's" in low) and "weight" in low:
            # Correct typo `Maximum use’s weight` -> `Maximum user’s weight` per user confirmation
            fields.append({
                "key": "max_user_weight",
                "shared_key": "max_user_weight",
                "label": "最大使用者体重 (Maximum user’s weight)",
                "type": "text",
                "default": val_clean or "200kg",
                "template": "Maximum user\u2019s weight specified by manufacturer: {value}",
                "optional": False,
            })
        elif "training load" in low:
            fields.append({
                "key": "max_training_load",
                "shared_key": "max_training_load",
                "label": "最大训练载荷 (Maximum training load，选填)",
                "type": "text",
                "default": val_clean,
                "template": "Maximum training load specified by manufacturer: {value}",
                "optional": True,
            })
        else:
            key = sanitize_schema_id(label_clean)[:28]
            fields.append({
                "key": key,
                "shared_key": key,
                "label": label_clean,
                "type": "text",
                "default": val_clean,
                "template": f"{label_clean}: {{value}}",
                "optional": False,
            })

    # If Datasheet mentions Maximum training load and report omitted it, append as optional field
    if "maximum training load" in ds_lower and not any(f["key"] == "max_training_load" for f in fields):
        fields.append({
            "key": "max_training_load",
            "shared_key": "max_training_load",
            "label": "最大训练载荷 (Maximum training load，选填)",
            "type": "text",
            "default": "",
            "template": "Maximum training load specified by manufacturer: {value}",
            "optional": True,
        })

    return fields, footer_line


def build_schema_deterministic(
    block_meta: dict[str, Any],
    master_rel_path: str,
    datasheet_text: str = "",
) -> dict[str, Any]:
    """Build a complete, editable `generic` JSON Schema purely deterministically (offline-safe)."""
    header_fields, footer_line = _parse_header_fields_deterministic(
        block_meta.get("header_lines") or [], datasheet_text
    )
    default_sample: dict[str, Any] = {f["key"]: f.get("default", "") for f in header_fields}

    # Detect artwork note convention from reference block
    note_joined = " ".join(block_meta.get("note_lines") or []).lower()
    if "instruction" in note_joined and "marking" in note_joined:
        artwork_options = [
            {"key": "instruction", "label": "说明书 (instruction)", "en": "instruction"},
            {"key": "marking", "label": "标识 (marking)", "en": "marking"},
            {"key": "package", "label": "包装 (package)", "en": "package"},
        ]
        default_sample["artwork"] = {"instruction": True, "marking": True, "package": False}
    else:
        artwork_options = [
            {"key": "instructions", "label": "说明书 (instructions)", "en": "instructions"},
            {"key": "labels", "label": "标签 (labels)", "en": "labels"},
            {"key": "package", "label": "包装 (package)", "en": "package"},
        ]
        default_sample["artwork"] = {"instructions": False, "labels": False, "package": False}
    default_sample["additional_notes"] = ""

    clean_rows = []
    for r in block_meta.get("rows", []):
        row_copy = {
            "row_index": r["row_index"],
            "row_type": r["row_type"],
            "clause": r["clause"],
            "description": r["description"],
            "cn_hint": r.get("cn_hint", ""),
            "group": r.get("group", ""),
            "default_result": r.get("default_result", ""),
        }
        clean_rows.append(row_copy)

    code = block_meta["code"]
    short_code = block_meta["short_code"]
    schema_id = block_meta["suggested_id"]

    return {
        "schema_id": schema_id,
        "code": code,
        "short_code": short_code,
        "name": code,
        "full_title": block_meta["full_title"],
        "engine_mode": "generic",
        "header_position": block_meta.get("header_position", "after_title"),
        "header_footer_line": footer_line,
        "region": "EN / ISO",
        "category": "Fitness / Light Industry",
        "default_section_no": block_meta.get("section_no", "1"),
        "master_template": master_rel_path,
        "filename_prefix": f"{short_code}_TestResults",
        "builtin": False,
        "ratings": block_meta.get("ratings") or ["Pass", "Fail", "N/A", "N/C"],
        "note_modifier": "See Note",
        "see_note_format": block_meta.get("see_note_format", "{base}({note})"),
        "header_fields": header_fields,
        "feature_switches": [],
        "artwork_options": artwork_options,
        "default_sample": default_sample,
        "linkage_rules": [],
        "rows": clean_rows,
    }


def enrich_schema_with_llm(
    base_schema: dict[str, Any],
    block_meta: dict[str, Any],
    datasheet_text: str,
    preset: dict[str, Any] | None,
) -> tuple[dict[str, Any], str, str]:
    """Use configured OpenAI-compatible LLM to enrich cn_hints, display name, options, and linkage rules.

    Falls back gracefully to `base_schema` when no API preset is active or the call fails.
    Returns `(schema, mode, detail)` where `mode` is `"llm"` or `"offline_fallback"`.
    """
    if not preset or not preset.get("base_url") or not preset.get("model"):
        return base_schema, "offline_fallback", "未配置 API，已使用本地确定性结构提取。"

    clause_brief = [
        {"clause": r["clause"], "description": r["description"]}
        for r in base_schema.get("rows", [])
        if r.get("row_type") == "clause"
    ]
    sys_prompt = (
        "You are an SGS light-industry testing standard engineer. "
        "Given a parsed test standard schema and optional Datasheet text, return ONLY a valid JSON object with:\n"
        "- `name`: concise Chinese+Code display name (e.g. `EN ISO 20957-1:2024 (健身器材通用安全)`)\n"
        "- `category`: concise product category\n"
        "- `cn_hints`: object mapping each clause number to a brief Chinese hint (<=24 chars)\n"
        "- `header_field_options`: optional object mapping header_field `key` to list of dropdown options if applicable\n"
        "Do NOT alter clause numbers or drop clauses."
    )
    user_prompt = json.dumps(
        {
            "code": base_schema["code"],
            "full_title": base_schema["full_title"],
            "header_fields": base_schema["header_fields"],
            "clauses": clause_brief,
            "datasheet_excerpt": (datasheet_text or "")[:12000],
        },
        ensure_ascii=False,
    )
    try:
        enriched = chat_json(
            base_url=preset["base_url"],
            api_key=preset.get("api_key", ""),
            model=preset["model"],
            system_prompt=sys_prompt,
            user_prompt=user_prompt,
        )
        out = copy.deepcopy(base_schema)
        if isinstance(enriched.get("name"), str) and enriched["name"].strip():
            out["name"] = enriched["name"].strip()
        if isinstance(enriched.get("category"), str) and enriched["category"].strip():
            out["category"] = enriched["category"].strip()
        hints = enriched.get("cn_hints")
        if isinstance(hints, dict):
            for r in out["rows"]:
                c = r.get("clause")
                if c and isinstance(hints.get(c), str) and hints[c].strip():
                    r["cn_hint"] = hints[c].strip()
        field_opts = enriched.get("header_field_options")
        if isinstance(field_opts, dict):
            for f in out["header_fields"]:
                opts = field_opts.get(f["key"])
                if isinstance(opts, list) and len(opts) >= 2:
                    f["type"] = "select"
                    f["options"] = [str(o) for o in opts]
        return out, "llm", f"已通过 {preset['model']} 完成智能字段与中文提示补全。"
    except Exception as exc:
        return base_schema, "offline_fallback", f"AI 调用失败，已自动降级为本地确定性提取（{exc}）。"
