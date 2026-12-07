"""Extract a clean, minimal XML master template from CZHL261001774101BC.docx.

Keeps exact styles.xml (Arial Unicode MS), fontTable.xml, theme, A4 page setup,
and ONLY body elements from `Details of Sample Description:` through the bottom
`Note:` paragraphs (removing cover, chemical sections, headers/footers, and
embedded sample photos).
"""
from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path
from lxml import etree

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
NS = {"w": W}


def get_text(el: etree._Element) -> str:
    return "".join(el.itertext())


def extract_master(source_docx: Path, output_docx: Path, dump_rows_json: Path | None = None) -> dict:
    output_docx.parent.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(source_docx, "r") as zin:
        doc_xml = etree.fromstring(zin.read("word/document.xml"))
        rels_xml = etree.fromstring(zin.read("word/_rels/document.xml.rels"))
        ct_xml = etree.fromstring(zin.read("[Content_Types].xml"))

        body = doc_xml.find("w:body", NS)
        children = list(body)

        start_idx = None
        end_idx = None
        for idx, ch in enumerate(children):
            txt = get_text(ch).strip()
            if txt.startswith("Details of Sample Description:") and start_idx is None:
                start_idx = idx
            elif start_idx is not None and idx > start_idx and "Test Part Description" in txt:
                end_idx = idx
                break

        if start_idx is None or end_idx is None:
            raise RuntimeError(f"Could not locate 16 CFR 1512 slice (start={start_idx}, end={end_idx})")

        # Trim any trailing empty/page-break-only paragraph right before Test Part Description
        kept_elements = []
        for ch in children[start_idx:end_idx]:
            tag = etree.QName(ch).localname
            if tag == "p" and not get_text(ch).strip() and ch.find(".//w:br", NS) is not None:
                continue
            kept_elements.append(ch)

        sect_pr = body.find("w:sectPr", NS)
        if sect_pr is None:
            raise RuntimeError("Missing w:sectPr in source document")

        # Clean header/footer references and titlePg from sectPr (snippet only)
        for tag_name in ("headerReference", "footerReference", "titlePg"):
            for node in list(sect_pr.findall(f"w:{tag_name}", NS)):
                sect_pr.remove(node)

        # Replace body children with kept elements + sectPr
        for ch in list(body):
            body.remove(ch)
        for ch in kept_elements:
            body.append(ch)
        body.append(sect_pr)

        # Inspect table rows for schema verification / export
        tbl = body.find("w:tbl", NS)
        if tbl is None:
            raise RuntimeError("Missing clause table in extracted slice")
        rows = tbl.findall("w:tr", NS)
        extracted_rows = []
        for r_idx, tr in enumerate(rows):
            if r_idx == 0:
                continue
            tcs = tr.findall("w:tc", NS)
            if len(tcs) == 1:
                extracted_rows.append({
                    "row_index": r_idx,
                    "row_type": "group",
                    "clause": "",
                    "description": get_text(tcs[0]).strip(),
                    "reference_result": "",
                })
            elif len(tcs) == 3:
                c_txt = get_text(tcs[0]).strip()
                d_txt = get_text(tcs[1]).strip()
                r_txt = get_text(tcs[2]).strip()
                is_info = r_txt == "-"
                extracted_rows.append({
                    "row_index": r_idx,
                    "row_type": "info" if is_info else "clause",
                    "clause": c_txt,
                    "description": d_txt,
                    "reference_result": r_txt,
                })
            else:
                raise RuntimeError(f"Unexpected column count {len(tcs)} at row {r_idx}")

        if dump_rows_json is not None:
            dump_rows_json.parent.mkdir(parents=True, exist_ok=True)
            dump_rows_json.write_text(json.dumps(extracted_rows, ensure_ascii=False, indent=2), encoding="utf-8")

        # Strip unused relationships (images, headers, footers, footnotes, endnotes)
        drop_rel_types = {
            "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image",
            "http://schemas.openxmlformats.org/officeDocument/2006/relationships/header",
            "http://schemas.openxmlformats.org/officeDocument/2006/relationships/footer",
        }
        removed_targets = set()
        for rel in list(rels_xml):
            rtype = rel.get("Type", "")
            target = rel.get("Target", "")
            if rtype in drop_rel_types:
                rels_xml.remove(rel)
                removed_targets.add(f"word/{target.lstrip('/')}")

        # Strip overrides for removed headers/footers in [Content_Types].xml
        for ov in list(ct_xml):
            if etree.QName(ov).localname == "Override":
                part = ov.get("PartName", "").lstrip("/")
                if part in removed_targets:
                    ct_xml.remove(ov)

        # Write lean master .docx
        with zipfile.ZipFile(output_docx, "w", compression=zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                name = item.filename
                if name.startswith("word/media/") or name in removed_targets:
                    continue
                if name.startswith("word/header") or name.startswith("word/footer"):
                    continue
                if name.startswith("word/_rels/header") or name.startswith("word/_rels/footer"):
                    continue
                if name == "word/document.xml":
                    zout.writestr(item, etree.tostring(doc_xml, xml_declaration=True, encoding="UTF-8", standalone="yes"))
                elif name == "word/_rels/document.xml.rels":
                    zout.writestr(item, etree.tostring(rels_xml, xml_declaration=True, encoding="UTF-8", standalone="yes"))
                elif name == "[Content_Types].xml":
                    zout.writestr(item, etree.tostring(ct_xml, xml_declaration=True, encoding="UTF-8", standalone="yes"))
                else:
                    zout.writestr(item, zin.read(name))

    return {
        "total_body_elements": len(kept_elements),
        "total_table_rows": len(rows),
        "group_rows": sum(1 for r in extracted_rows if r["row_type"] == "group"),
        "info_rows": sum(1 for r in extracted_rows if r["row_type"] == "info"),
        "clause_rows": sum(1 for r in extracted_rows if r["row_type"] == "clause"),
        "output_bytes": output_docx.stat().st_size,
    }


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("Usage: python extract_master.py <source.docx> <output_master.docx> [dump_rows.json]")
        sys.exit(1)
    src = Path(sys.argv[1])
    dst = Path(sys.argv[2])
    dump = Path(sys.argv[3]) if len(sys.argv) >= 4 else None
    summary = extract_master(src, dst, dump)
    print(json.dumps(summary, indent=2))
