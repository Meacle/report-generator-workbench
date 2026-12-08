"""Pixel-level XML fidelity tests for master-cloned .docx export."""
from __future__ import annotations

import io
import zipfile
from lxml import etree

from app.docx_exporter import build_export_filename, export_report_docx
from app.engine import evaluate_linkage
from app.schema_loader import load_schema

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
NS = {"w": W}


def _text(el: etree._Element) -> str:
    return "".join(el.itertext())


def _sample_report_data() -> dict:
    schema = load_schema("cfr_1512")
    sample = {
        "max_saddle_height": "1370",
        "bike_type": "adult",
        "min_saddle_height_under_560": False,
        "wheels_same": True,
        "wheel_size": '27.5"x2.125"',
        "wheel_front": "",
        "wheel_rear": "",
        "speed_mode": "multi",
        "speed_count": "7",
        "fork": "Suspension",
        "frame": "Rigid",
        "front_brakes": ["Disc brake"],
        "rear_brakes": ["Disc brake"],
        "stem_type": "threadless",
        "has_hand_lever_extensions": False,
        "has_toe_clips": False,
        "side_reflector_type": "spoke",
        "reflectors": {
            "front": "Colorless",
            "rear": "Red",
            "wheel": "Colorless",
            "pedal": "Yellow",
        },
        "reflector_reports": [
            {"report_no": "1061.22565", "date": "2026-05-15", "issued_by": "ACT lab"},
        ],
        "others": {
            "qr_seat_post": True,
            "qr_front": False,
            "qr_rear": False,
            "training_wheels": False,
            "horn_or_bell": False,
            "luggage_front": False,
            "luggage_rear": False,
            "custom": "",
        },
        "artwork": {"instructions": True, "labels": True, "package": False},
        "additional_notes": "",
    }
    clauses = evaluate_linkage(sample, schema)
    clauses["19.a"] = {"result": "Pass", "see_note": True, "note_ref": 2}
    clauses["19.b"] = {"result": "Fail", "see_note": True, "note_ref": 2}
    return {
        "standard_id": "cfr_1512",
        "report_no": "CZHL261001774101BC",
        "sample_model": "158335636",
        "section_no": "2",
        "sample": sample,
        "clause_results": clauses,
    }


def test_exported_docx_xml_parity_with_reference():
    schema = load_schema("cfr_1512")
    report = _sample_report_data()
    docx_bytes, filename = export_report_docx(report, schema, date_str="20261207")

    assert filename == "16CFR1512_TestResults_CZHL261001774101BC_20261207.docx"

    with zipfile.ZipFile(io.BytesIO(docx_bytes), "r") as z:
        doc = etree.fromstring(z.read("word/document.xml"))
        styles = etree.fromstring(z.read("word/styles.xml"))

    # Global font default preserved
    rfonts = styles.find(".//w:docDefaults//w:rFonts", NS)
    assert rfonts is not None and rfonts.get(f"{{{W}}}ascii") == "Arial Unicode MS"

    body = doc.find("w:body", NS)
    children = [el for el in body if etree.QName(el).localname in ("p", "tbl")]

    # Starts directly at Details of Sample Description: (NO Test Results: line)
    assert _text(children[0]) == "Details of Sample Description:"
    assert not any("Test Results:" in _text(el) for el in children)

    # Custom section number with bold + single underline preserved
    tbl_idx = next(i for i, el in enumerate(children) if etree.QName(el).localname == "tbl")
    title_p = children[tbl_idx - 1]
    assert _text(title_p) == "2. Requirements For Bicycles (16 CFR 1512)"
    assert title_p.find(".//w:r/w:rPr/w:b", NS) is not None
    u_el = title_p.find(".//w:r/w:rPr/w:u", NS)
    assert u_el is not None and u_el.get(f"{{{W}}}val") == "single"

    # Table grid widths, borders, 100 rows, Row 0 grey #D3D3D3 & tblHeader, group rows white + bold
    tbl = children[tbl_idx]
    grid_cols = [c.get(f"{{{W}}}w") for c in tbl.findall("w:tblGrid/w:gridCol", NS)]
    assert grid_cols == ["1448", "5881", "2300"]

    rows = tbl.findall("w:tr", NS)
    assert len(rows) == 100

    # Header row shading & tblHeader
    assert rows[0].find("w:trPr/w:tblHeader", NS) is not None
    hdr_fills = [tc.find(".//w:shd", NS).get(f"{{{W}}}fill") for tc in rows[0].findall("w:tc", NS)]
    assert hdr_fills == ["D3D3D3", "D3D3D3", "D3D3D3"]

    # Group row (Row 3: 3 Requirements In General) has gridSpan=3, NO fill, bold 10pt
    r3_tc = rows[3].findall("w:tc", NS)[0]
    assert r3_tc.find(".//w:gridSpan", NS).get(f"{{{W}}}val") == "3"
    assert r3_tc.find(".//w:shd", NS) is None
    assert r3_tc.find(".//w:r/w:rPr/w:b", NS) is not None

    # Replaced Result cell preserves sz=20 (10pt) and uses numbered See Note 1/2 when 2+ Notes exist
    r76_tcs = rows[76].findall("w:tc", NS)
    assert _text(r76_tcs[0]) == "16.g"
    assert _text(r76_tcs[2]) == "See Note 1"
    assert r76_tcs[2].find(".//w:r/w:rPr/w:sz", NS).get(f"{{{W}}}val") == "20"

    # Combinable Pass (See Note 2) & Fail (See Note 2) exported cleanly with sz=20
    r92_tcs = rows[92].findall("w:tc", NS)
    assert _text(r92_tcs[0]) == "19.a"
    assert _text(r92_tcs[2]) == "Pass (See Note 2)"
    assert r92_tcs[2].find(".//w:r/w:rPr/w:sz", NS).get(f"{{{W}}}val") == "20"
    r96_tcs = rows[96].findall("w:tc", NS)
    assert _text(r96_tcs[0]) == "19.b"
    assert _text(r96_tcs[2]) == "Fail (See Note 2)"

    # Bottom Note paragraphs: Note: + 1.<tab>Reflector... + (Report...) + 2.<tab>Only artwork...
    note_ps = children[tbl_idx + 1 :]
    assert len(note_ps) == 4
    assert _text(note_ps[0]) == "Note:"
    assert _text(note_ps[1]) == "1.Reflector test reports were submitted by clients at time of testing; "
    assert note_ps[1].find(".//w:tab", NS) is not None
    assert _text(note_ps[2]) == "(Report No.: 1061.22565, Date: MAY. 15, 2026, Issued by: ACT lab)."
    assert _text(note_ps[3]) == "2.Only artwork of instructions and labels was provided."
    assert note_ps[3].find(".//w:tab", NS) is not None
    for np in note_ps:
        assert np.find("w:pPr/w:jc", NS).get(f"{{{W}}}val") == "both"
        assert np.find("w:pPr/w:spacing", NS).get(f"{{{W}}}line") == "240"


def test_export_without_others_and_without_notes_and_filename_fallback():
    schema = load_schema("cfr_1512")
    report = _sample_report_data()
    report["report_no"] = ""
    report["sample_model"] = "SKU/158335636 A"
    report["sample"]["others"]["qr_seat_post"] = False
    report["sample"]["reflector_reports"] = []
    report["sample"]["artwork"] = {"instructions": False, "labels": False, "package": False}

    docx_bytes, filename = export_report_docx(report, schema, date_str="20261207")
    assert filename == "16CFR1512_TestResults_SKU_158335636_A_20261207.docx"
    assert build_export_filename({"report_no": "", "sample_model": ""}, schema, "20261207") == "16CFR1512_TestResults_Draft_20261207.docx"

    with zipfile.ZipFile(io.BytesIO(docx_bytes), "r") as z:
        doc = etree.fromstring(z.read("word/document.xml"))
    body = doc.find("w:body", NS)
    children = [el for el in body if etree.QName(el).localname in ("p", "tbl")]
    tbl_idx = next(i for i, el in enumerate(children) if etree.QName(el).localname == "tbl")

    # No Others paragraph, no Note paragraphs
    assert not any("Others:" in _text(el) for el in children[:tbl_idx])
    assert children[tbl_idx + 1 :] == []
