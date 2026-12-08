"""Master-template XML cloner & Word (.docx) exporter for SGS Test Results."""
from __future__ import annotations

import copy
import io
import re
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any
from lxml import etree

from app.engine import build_note_items, build_note_paragraphs, build_sample_description_lines, format_clause_result
from app.schema_loader import BASE_DIR

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
XML_NS = "http://www.w3.org/XML/1998/namespace"
NS = {"w": W}


def _get_text(el: etree._Element) -> str:
    return "".join(el.itertext())


def _set_paragraph_text_preserving_style(p: etree._Element, text: str) -> None:
    """Replace all runs in a paragraph with a single run cloned from the first run's rPr."""
    runs = p.findall("w:r", NS)
    template_rpr = None
    if runs:
        first_rpr = runs[0].find("w:rPr", NS)
        if first_rpr is not None:
            template_rpr = copy.deepcopy(first_rpr)

    # Remove all runs and proofErr/bookmark elements while keeping w:pPr intact
    for child in list(p):
        if etree.QName(child).localname != "pPr":
            p.remove(child)

    new_run = etree.SubElement(p, f"{{{W}}}r")
    if template_rpr is not None:
        new_run.append(template_rpr)

    # Support tab separator (e.g. `1.\tReflector...`) using genuine Word <w:tab/>
    if "\t" in text:
        parts = text.split("\t")
        for idx, part in enumerate(parts):
            if part:
                t_el = etree.SubElement(new_run, f"{{{W}}}t")
                if part.startswith(" ") or part.endswith(" "):
                    t_el.set(f"{{{XML_NS}}}space", "preserve")
                t_el.text = part
            if idx < len(parts) - 1:
                etree.SubElement(new_run, f"{{{W}}}tab")
    else:
        t_el = etree.SubElement(new_run, f"{{{W}}}t")
        if text.startswith(" ") or text.endswith(" "):
            t_el.set(f"{{{XML_NS}}}space", "preserve")
        t_el.text = text


def sanitize_filename_token(raw: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\s]+', "_", (raw or "").strip()).strip("_")
    return cleaned or "Draft"


def build_export_filename(report_data: dict[str, Any], schema: dict[str, Any], date_str: str | None = None) -> str:
    prefix = schema.get("filename_prefix") or schema.get("schema_id", "TestResults")
    ident = (report_data.get("report_no") or "").strip() or (report_data.get("sample_model") or "").strip() or "Draft"
    safe_ident = sanitize_filename_token(ident)
    dt = date_str or datetime.now().strftime("%Y%m%d")
    return f"{prefix}_{safe_ident}_{dt}.docx"


def export_report_docx(
    report_data: dict[str, Any],
    schema: dict[str, Any],
    date_str: str | None = None,
) -> tuple[bytes, str]:
    """Clone master XML template and inject sample description, section title, clause results, and notes."""
    master_rel = schema["master_template"]
    master_path = Path(master_rel)
    if not master_path.is_absolute():
        master_path = BASE_DIR / master_rel
    if not master_path.exists():
        raise FileNotFoundError(f"Master template not found: {master_path}")

    sample = report_data.get("sample") or {}
    clause_results = report_data.get("clause_results") or {}
    section_no = str(report_data.get("section_no") or schema.get("default_section_no", "1")).strip().rstrip(".")

    desc_lines = build_sample_description_lines(sample, schema)
    note_items = build_note_items(sample)
    note_lines = build_note_paragraphs(sample)
    note_count = len(note_items)

    with zipfile.ZipFile(master_path, "r") as zin:
        doc_xml = etree.fromstring(zin.read("word/document.xml"))
        body = doc_xml.find("w:body", NS)
        children = list(body)

        # Locate anchors in master template:
        # 0: Details of Sample Description:
        # 1..idx_title-1: Sample description template lines
        # idx_title: "1. Requirements For Bicycles (16 CFR 1512)"
        # idx_tbl: clause table
        # idx_tbl+1..before sectPr: Note paragraphs
        idx_details = None
        idx_tbl = None
        for i, ch in enumerate(children):
            local = etree.QName(ch).localname
            if local == "p" and idx_details is None and "Details of Sample Description:" in _get_text(ch):
                idx_details = i
            elif local == "tbl" and idx_tbl is None:
                idx_tbl = i

        if idx_details is None or idx_tbl is None or idx_tbl <= idx_details + 1:
            raise RuntimeError("Master template structure invalid: missing Details heading or table")

        idx_title = idx_tbl - 1
        title_p = children[idx_title]
        tbl = children[idx_tbl]

        # 1. Replace sample description paragraphs (cloning exact XML style from first description paragraph)
        desc_template_p = copy.deepcopy(children[idx_details + 1])
        for old_p in children[idx_details + 1 : idx_title]:
            body.remove(old_p)

        insert_pos = list(body).index(title_p)
        for line in desc_lines:
            p_clone = copy.deepcopy(desc_template_p)
            _set_paragraph_text_preserving_style(p_clone, line)
            body.insert(insert_pos, p_clone)
            insert_pos += 1

        # 2. Update section heading number while preserving exact bold + underline rPr
        full_title = schema.get("full_title", "Requirements For Bicycles (16 CFR 1512)")
        title_text = f"{section_no}. {full_title}" if section_no else full_title
        _set_paragraph_text_preserving_style(title_p, title_text)

        # 3. Replace ONLY Result column text inside master table (100% XML fidelity)
        table_rows = tbl.findall("w:tr", NS)
        for row_spec in schema.get("rows", []):
            if row_spec["row_type"] == "group":
                continue
            r_idx = row_spec["row_index"]
            if r_idx >= len(table_rows):
                continue
            tr = table_rows[r_idx]
            tcs = tr.findall("w:tc", NS)
            if len(tcs) != 3:
                continue
            clause_key = row_spec["clause"]
            raw_val = clause_results.get(clause_key)
            val = format_clause_result(
                raw_val,
                default=str(row_spec.get("default_result", "")),
                note_count=note_count,
            )

            result_tc = tcs[2]
            result_p = result_tc.find("w:p", NS)
            if result_p is not None:
                _set_paragraph_text_preserving_style(result_p, val)

        # 4. Replace bottom Note paragraphs (cloning exact Note style from master)
        after_tbl = list(body)[list(body).index(tbl) + 1 :]
        old_note_ps = [el for el in after_tbl if etree.QName(el).localname == "p"]
        if not old_note_ps:
            raise RuntimeError("Master template missing Note paragraph template")
        note_template_p = copy.deepcopy(old_note_ps[0])
        for old_np in old_note_ps:
            body.remove(old_np)

        sect_pr = body.find("w:sectPr", NS)
        note_insert_pos = list(body).index(sect_pr) if sect_pr is not None else len(list(body))
        for note_text in note_lines:
            np_clone = copy.deepcopy(note_template_p)
            _set_paragraph_text_preserving_style(np_clone, note_text)
            body.insert(note_insert_pos, np_clone)
            note_insert_pos += 1

        # Write out cloned .docx bytes
        out_buf = io.BytesIO()
        with zipfile.ZipFile(out_buf, "w", compression=zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                if item.filename == "word/document.xml":
                    zout.writestr(
                        item,
                        etree.tostring(doc_xml, xml_declaration=True, encoding="UTF-8", standalone="yes"),
                    )
                else:
                    zout.writestr(item, zin.read(item.filename))

    filename = build_export_filename(report_data, schema, date_str=date_str)
    return out_buf.getvalue(), filename
