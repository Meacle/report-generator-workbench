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
    prefix = schema.get("filename_prefix") or f"{schema.get('short_code') or schema.get('schema_id', 'STD')}_TestResults"
    ident = (report_data.get("report_no") or "").strip() or (report_data.get("sample_model") or "").strip() or "Draft"
    safe_ident = sanitize_filename_token(ident)
    dt = date_str or datetime.now().strftime("%Y%m%d")
    return f"{prefix}_{safe_ident}_{dt}.docx"


def build_combined_filename(
    schemas: list[dict[str, Any]],
    report_meta: dict[str, Any],
    date_str: str | None = None,
) -> str:
    if len(schemas) == 1:
        return build_export_filename(report_meta, schemas[0], date_str=date_str)
    if len(schemas) <= 3:
        codes = "+".join(
            sanitize_filename_token(s.get("short_code") or s.get("code") or s["schema_id"])
            for s in schemas
        )
    else:
        codes = "Multi"
    ident = (report_meta.get("report_no") or "").strip() or (report_meta.get("sample_model") or "").strip() or "Draft"
    safe_ident = sanitize_filename_token(ident)
    dt = date_str or datetime.now().strftime("%Y%m%d")
    return f"{codes}_TestResults_{safe_ident}_{dt}.docx"


def _make_fallback_note_p(text: str) -> etree._Element:
    p = etree.Element(f"{{{W}}}p")
    pPr = etree.SubElement(p, f"{{{W}}}pPr")
    rPr_p = etree.SubElement(pPr, f"{{{W}}}rPr")
    etree.SubElement(rPr_p, f"{{{W}}}sz").set(f"{{{W}}}val", "20")
    etree.SubElement(rPr_p, f"{{{W}}}szCs").set(f"{{{W}}}val", "20")
    r = etree.SubElement(p, f"{{{W}}}r")
    rPr = etree.SubElement(r, f"{{{W}}}rPr")
    etree.SubElement(rPr, f"{{{W}}}noProof")
    etree.SubElement(rPr, f"{{{W}}}color").set(f"{{{W}}}val", "000000")
    etree.SubElement(rPr, f"{{{W}}}sz").set(f"{{{W}}}val", "20")
    etree.SubElement(rPr, f"{{{W}}}szCs").set(f"{{{W}}}val", "20")
    _set_paragraph_text_preserving_style(p, text)
    return p


def export_report_docx(
    report_data: dict[str, Any],
    schema: dict[str, Any],
    date_str: str | None = None,
) -> tuple[bytes, str]:
    """Clone master XML template and inject header parameters, section title, clause results, and notes."""
    master_rel = schema["master_template"]
    master_path = Path(master_rel)
    if not master_path.is_absolute():
        master_path = BASE_DIR / master_rel
    if not master_path.exists():
        raise FileNotFoundError(f"Master template not found: {master_path}")

    sample = report_data.get("sample") or {}
    clause_results = report_data.get("clause_results") or {}
    section_no = str(report_data.get("section_no") or schema.get("default_section_no", "1")).strip().rstrip(".")
    header_position = schema.get("header_position", "before_title")
    see_note_fmt = schema.get("see_note_format", "{base} ({note})")

    desc_lines = build_sample_description_lines(sample, schema)
    note_items = build_note_items(sample, schema=schema)
    note_lines = build_note_paragraphs(sample, schema=schema)
    note_count = len(note_items)

    with zipfile.ZipFile(master_path, "r") as zin:
        doc_xml = etree.fromstring(zin.read("word/document.xml"))
        body = doc_xml.find("w:body", NS)
        children = list(body)

        idx_tbl = next((i for i, ch in enumerate(children) if etree.QName(ch).localname == "tbl"), None)
        if idx_tbl is None:
            raise RuntimeError("Master template structure invalid: missing table")
        tbl = children[idx_tbl]

        if header_position == "before_title":
            idx_details = next(
                (i for i, ch in enumerate(children[:idx_tbl]) if etree.QName(ch).localname == "p" and "Details of Sample Description:" in _get_text(ch)),
                None,
            )
            if idx_details is None or idx_tbl <= idx_details + 1:
                raise RuntimeError("Master template structure invalid: missing Details heading")
            idx_title = idx_tbl - 1
            title_p = children[idx_title]

            desc_template_p = copy.deepcopy(children[idx_details + 1])
            for old_p in children[idx_details + 1 : idx_title]:
                body.remove(old_p)

            insert_pos = list(body).index(title_p)
            for line in desc_lines:
                p_clone = copy.deepcopy(desc_template_p)
                _set_paragraph_text_preserving_style(p_clone, line)
                body.insert(insert_pos, p_clone)
                insert_pos += 1
        else:
            # Generic `after_title` layout (e.g. EN ISO 20957: Title -> a) b) c) d) e) -> Table)
            pre_tbl_ps = [ch for ch in children[:idx_tbl] if etree.QName(ch).localname == "p"]
            if not pre_tbl_ps:
                raise RuntimeError("Master template missing title paragraph before table")
            title_p = pre_tbl_ps[0]
            hdr_ps = pre_tbl_ps[1:]
            hdr_template_p = copy.deepcopy(hdr_ps[0]) if hdr_ps else _make_fallback_note_p("")
            for old_p in hdr_ps:
                body.remove(old_p)

            insert_pos = list(body).index(tbl)
            for line in desc_lines:
                p_clone = copy.deepcopy(hdr_template_p)
                _set_paragraph_text_preserving_style(p_clone, line)
                body.insert(insert_pos, p_clone)
                insert_pos += 1

        # 2. Update section heading number while preserving exact bold + underline rPr
        full_title = schema.get("full_title", "Requirements For Bicycles (16 CFR 1512)")
        title_text = f"{section_no}. {full_title}" if section_no else full_title
        _set_paragraph_text_preserving_style(title_p, title_text)

        # 3. Replace ONLY Result column text inside master table (100% XML fidelity; skips group & 2-col readonly rows)
        table_rows = tbl.findall("w:tr", NS)
        for row_spec in schema.get("rows", []):
            if row_spec["row_type"] in ("group", "readonly"):
                continue
            r_idx = row_spec["row_index"]
            if r_idx >= len(table_rows):
                continue
            tr = table_rows[r_idx]
            tcs = tr.findall("w:tc", NS)
            if len(tcs) < 3:
                continue
            clause_key = row_spec["clause"]
            raw_val = clause_results.get(clause_key)
            val = format_clause_result(
                raw_val,
                default=str(row_spec.get("default_result", "")),
                note_count=note_count,
                see_note_format=see_note_fmt,
            )

            result_tc = tcs[2]
            result_p = result_tc.find("w:p", NS)
            if result_p is not None:
                _set_paragraph_text_preserving_style(result_p, val)

        # 4. Replace bottom Note paragraphs (cloning exact Note style from master or fallback 10pt)
        after_tbl = list(body)[list(body).index(tbl) + 1 :]
        old_note_ps = [el for el in after_tbl if etree.QName(el).localname == "p"]
        note_template_p = copy.deepcopy(old_note_ps[0]) if old_note_ps else _make_fallback_note_p("")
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


def _merge_styles(base_styles: etree._Element, extra_styles: etree._Element) -> None:
    existing = {
        st.get(f"{{{W}}}styleId")
        for st in base_styles.findall("w:style", NS)
        if st.get(f"{{{W}}}styleId")
    }
    for st in extra_styles.findall("w:style", NS):
        sid = st.get(f"{{{W}}}styleId")
        if sid and sid not in existing:
            base_styles.append(copy.deepcopy(st))
            existing.add(sid)


def _merge_numbering_and_remap(
    base_num: etree._Element | None,
    extra_num: etree._Element | None,
    extra_elements: list[etree._Element],
) -> etree._Element | None:
    """Merge extra_num into base_num with fresh abstractNumId & numId so lists restart cleanly at a)."""
    if extra_num is None:
        return base_num
    if base_num is None:
        return copy.deepcopy(extra_num)

    used_abs = {
        int(el.get(f"{{{W}}}abstractNumId"))
        for el in base_num.findall("w:abstractNum", NS)
        if el.get(f"{{{W}}}abstractNumId", "").isdigit()
    }
    used_num = {
        int(el.get(f"{{{W}}}numId"))
        for el in base_num.findall("w:num", NS)
        if el.get(f"{{{W}}}numId", "").isdigit()
    }
    next_abs = max(used_abs, default=0) + 1
    next_num = max(used_num, default=0) + 1

    referenced_num_ids = {
        n.get(f"{{{W}}}val")
        for el in extra_elements
        for n in el.findall(".//w:numPr/w:numId", NS)
        if n.get(f"{{{W}}}val")
    }
    if not referenced_num_ids:
        return base_num

    abs_map: dict[str, str] = {}
    num_map: dict[str, str] = {}

    extra_nums = {
        n.get(f"{{{W}}}numId"): n
        for n in extra_num.findall("w:num", NS)
        if n.get(f"{{{W}}}numId")
    }
    extra_abs = {
        a.get(f"{{{W}}}abstractNumId"): a
        for a in extra_num.findall("w:abstractNum", NS)
        if a.get(f"{{{W}}}abstractNumId")
    }

    # Insert new w:abstractNum before first w:num in base_num (OOXML schema order requirement)
    first_num = base_num.find("w:num", NS)
    abs_insert_idx = list(base_num).index(first_num) if first_num is not None else len(base_num)

    for old_nid in sorted(referenced_num_ids):
        num_el = extra_nums.get(old_nid)
        if num_el is None:
            continue
        abs_ref = num_el.find("w:abstractNumId", NS)
        old_aid = abs_ref.get(f"{{{W}}}val") if abs_ref is not None else None
        new_aid = None
        if old_aid and old_aid in extra_abs:
            if old_aid not in abs_map:
                a_clone = copy.deepcopy(extra_abs[old_aid])
                new_aid = str(next_abs)
                next_abs += 1
                a_clone.set(f"{{{W}}}abstractNumId", new_aid)
                base_num.insert(abs_insert_idx, a_clone)
                abs_insert_idx += 1
                abs_map[old_aid] = new_aid
            else:
                new_aid = abs_map[old_aid]

        n_clone = copy.deepcopy(num_el)
        new_nid = str(next_num)
        next_num += 1
        n_clone.set(f"{{{W}}}numId", new_nid)
        if new_aid is not None:
            clone_abs_ref = n_clone.find("w:abstractNumId", NS)
            if clone_abs_ref is not None:
                clone_abs_ref.set(f"{{{W}}}val", new_aid)
        base_num.append(n_clone)
        num_map[old_nid] = new_nid

    # Remap w:numId on appended paragraphs
    for el in extra_elements:
        for n in el.findall(".//w:numPr/w:numId", NS):
            old_v = n.get(f"{{{W}}}val")
            if old_v in num_map:
                n.set(f"{{{W}}}val", num_map[old_v])

    return base_num


def _ensure_numbering_part_registered(rels_xml: etree._Element, ct_xml: etree._Element) -> None:
    num_rel_type = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/numbering"
    has_rel = any(r.get("Type") == num_rel_type for r in rels_xml)
    if not has_rel:
        used_ids = {r.get("Id", "") for r in rels_xml}
        idx = 100
        while f"rId{idx}" in used_ids:
            idx += 1
        rel = etree.SubElement(rels_xml, f"{{{rels_xml.nsmap[None]}}}Relationship")
        rel.set("Id", f"rId{idx}")
        rel.set("Type", num_rel_type)
        rel.set("Target", "numbering.xml")

    has_ct = any(ov.get("PartName") == "/word/numbering.xml" for ov in ct_xml)
    if not has_ct:
        ov = etree.SubElement(ct_xml, f"{{{ct_xml.nsmap[None]}}}Override")
        ov.set("PartName", "/word/numbering.xml")
        ov.set("ContentType", "application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml")


def export_combined_docx(
    items: list[tuple[dict[str, Any], dict[str, Any]]],
    report_meta: dict[str, Any],
    page_break_between: bool = False,
    date_str: str | None = None,
) -> tuple[bytes, str]:
    """Render 1..N selected standards in order (1., 2., 3....) and merge losslessly into one .docx."""
    if not items:
        raise ValueError("请至少选择一个标准进行导出")

    schemas = [sch for _, sch in items]
    if len(items) == 1:
        entry, sch = items[0]
        single_data = {
            **report_meta,
            "section_no": report_meta.get("section_no") or sch.get("default_section_no", "1"),
            "sample": entry.get("sample") or {},
            "clause_results": entry.get("clause_results") or {},
        }
        return export_report_docx(single_data, sch, date_str=date_str)

    # Render each standard independently with sequential section numbers 1, 2, 3...
    rendered_blobs: list[bytes] = []
    for idx, (entry, sch) in enumerate(items, start=1):
        sub_data = {
            **report_meta,
            "section_no": str(idx),
            "sample": entry.get("sample") or {},
            "clause_results": entry.get("clause_results") or {},
        }
        blob, _ = export_report_docx(sub_data, sch, date_str=date_str)
        rendered_blobs.append(blob)

    with zipfile.ZipFile(io.BytesIO(rendered_blobs[0]), "r") as zbase:
        base_doc = etree.fromstring(zbase.read("word/document.xml"))
        base_styles = etree.fromstring(zbase.read("word/styles.xml"))
        base_rels = etree.fromstring(zbase.read("word/_rels/document.xml.rels"))
        base_ct = etree.fromstring(zbase.read("[Content_Types].xml"))
        base_num = etree.fromstring(zbase.read("word/numbering.xml")) if "word/numbering.xml" in zbase.namelist() else None
        base_files = {item.filename: zbase.read(item.filename) for item in zbase.infolist()}

    base_body = base_doc.find("w:body", NS)
    sect_pr = base_body.find("w:sectPr", NS)

    for extra_blob in rendered_blobs[1:]:
        with zipfile.ZipFile(io.BytesIO(extra_blob), "r") as zext:
            ext_doc = etree.fromstring(zext.read("word/document.xml"))
            ext_styles = etree.fromstring(zext.read("word/styles.xml"))
            ext_num = etree.fromstring(zext.read("word/numbering.xml")) if "word/numbering.xml" in zext.namelist() else None

        _merge_styles(base_styles, ext_styles)
        ext_body = ext_doc.find("w:body", NS)
        ext_children = [
            copy.deepcopy(ch)
            for ch in ext_body
            if etree.QName(ch).localname != "sectPr"
        ]
        base_num = _merge_numbering_and_remap(base_num, ext_num, ext_children)

        # Separator between standards: 1 blank paragraph (default) or forced page break
        sep_p = etree.Element(f"{{{W}}}p")
        if page_break_between:
            sep_r = etree.SubElement(sep_p, f"{{{W}}}r")
            sep_br = etree.SubElement(sep_r, f"{{{W}}}br")
            sep_br.set(f"{{{W}}}type", "page")

        insert_at = list(base_body).index(sect_pr) if sect_pr is not None else len(base_body)
        base_body.insert(insert_at, sep_p)
        insert_at += 1
        for ch in ext_children:
            base_body.insert(insert_at, ch)
            insert_at += 1

    if base_num is not None:
        _ensure_numbering_part_registered(base_rels, base_ct)
        base_files["word/numbering.xml"] = etree.tostring(
            base_num, xml_declaration=True, encoding="UTF-8", standalone="yes"
        )

    base_files["word/document.xml"] = etree.tostring(
        base_doc, xml_declaration=True, encoding="UTF-8", standalone="yes"
    )
    base_files["word/styles.xml"] = etree.tostring(
        base_styles, xml_declaration=True, encoding="UTF-8", standalone="yes"
    )
    base_files["word/_rels/document.xml.rels"] = etree.tostring(
        base_rels, xml_declaration=True, encoding="UTF-8", standalone="yes"
    )
    base_files["[Content_Types].xml"] = etree.tostring(
        base_ct, xml_declaration=True, encoding="UTF-8", standalone="yes"
    )

    out_buf = io.BytesIO()
    with zipfile.ZipFile(out_buf, "w", compression=zipfile.ZIP_DEFLATED) as zout:
        for fname, content in base_files.items():
            zout.writestr(fname, content)

    filename = build_combined_filename(schemas, report_meta, date_str=date_str)
    return out_buf.getvalue(), filename
