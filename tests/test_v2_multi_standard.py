"""V2 integration & XML parity tests: 20957-1, 20957-4, combined export, importer, API presets."""
from __future__ import annotations

import copy
import io
import zipfile
from pathlib import Path
from lxml import etree
from fastapi.testclient import TestClient

from app.docx_exporter import build_combined_filename, export_combined_docx, export_report_docx
from app.engine import build_note_paragraphs, build_sample_description_lines, evaluate_linkage, format_clause_result
from app.importer import scan_reference_report
from app.main import create_app
from app.schema_loader import load_schema

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
NS = {"w": W}


def _txt(el: etree._Element) -> str:
    return "".join(el.itertext())


def test_20957_1_linkage_header_and_single_export_xml():
    sch = load_schema("en_iso_20957_1_2024")
    sample = copy.deepcopy(sch["default_sample"])

    # Default (no max_training_load) -> 4 param lines + footer line
    hdr_lines = build_sample_description_lines(sample, sch)
    assert hdr_lines == [
        "Number of Tested Specimen: 1 piece of sample",
        "Accuracy Class: Class C",
        "Usage class: Class H",
        "Maximum user\u2019s weight specified by manufacturer: 200kg",
        "Test details shown as following table:",
    ]

    # Fill optional max_training_load -> automatically included in order before footer
    sample_with_load = copy.deepcopy(sample)
    sample_with_load["max_training_load"] = "150kg"
    hdr_lines2 = build_sample_description_lines(sample_with_load, sch)
    assert "Maximum training load specified by manufacturer: 150kg" in hdr_lines2
    assert len(hdr_lines2) == 6

    # Linkage matches reference CZHL260901560801SP.docx (N/A + Pass(See Note) on 5.14..5.17.1)
    ev = evaluate_linkage(sample, sch)
    assert format_clause_result(ev["5.2"], see_note_format=sch["see_note_format"]) == "Pass"
    assert format_clause_result(ev["5.3.5"], see_note_format=sch["see_note_format"]) == "N/A"
    assert format_clause_result(ev["5.13"], see_note_format=sch["see_note_format"]) == "Pass"
    assert format_clause_result(ev["5.14"], see_note_format=sch["see_note_format"]) == "Pass(See Note)"
    assert format_clause_result(ev["5.17.1"], see_note_format=sch["see_note_format"]) == "Pass(See Note)"
    assert format_clause_result(ev["5.17.2"], see_note_format=sch["see_note_format"]) == "N/A"
    assert build_note_paragraphs(sample, schema=sch) == ["Note: Only artwork of instruction and marking were provided."]

    # Export single .docx and verify XML
    blob, fname = export_report_docx(
        {"report_no": "CZHL260901560801SP", "sample_model": "SF-4210", "section_no": "1", "sample": sample, "clause_results": ev},
        sch,
        date_str="20261215",
    )
    assert fname == "20957-1_TestResults_CZHL260901560801SP_20261215.docx"
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        doc = etree.fromstring(z.read("word/document.xml"))
    tbl = doc.find(".//w:tbl", NS)
    rows = tbl.findall("w:tr", NS)
    assert len(rows) == 31
    # Row 2 is 2-col readonly merged row `5.1 | General` untouched
    assert len(rows[2].findall("w:tc", NS)) == 2
    assert _txt(rows[2].findall("w:tc", NS)[0]).strip() == "5.1"
    assert _txt(rows[2].findall("w:tc", NS)[1]).strip() == "General"
    # Row 26 is 5.14 -> Pass(See Note)
    assert _txt(rows[26].findall("w:tc", NS)[2]).strip() == "Pass(See Note)"


def test_20957_4_linkage_and_combined_export_numid_isolation():
    sch1 = load_schema("en_iso_20957_1_2024")
    sch4 = load_schema("en_iso_20957_4_2016")

    s1 = copy.deepcopy(sch1["default_sample"])
    c1 = evaluate_linkage(s1, sch1)
    s4 = copy.deepcopy(sch4["default_sample"])
    c4 = evaluate_linkage(s4, sch4)

    # Pure weight bench (no barbell support): only 5.6 Pass, rest N/A
    assert c4["5.6"]["result"] == "Pass"
    for k in ("5.2.1", "5.2.2", "5.2.3", "5.3", "5.4", "5.5", "5.7"):
        assert c4[k]["result"] == "N/A"

    # Combined export (default: 1 blank paragraph separator, no page break)
    blob, fname = export_combined_docx(
        [
            ({"standard_id": sch1["schema_id"], "sample": s1, "clause_results": c1}, sch1),
            ({"standard_id": sch4["schema_id"], "sample": s4, "clause_results": c4}, sch4),
        ],
        {"report_no": "CZHL260901560801SP", "sample_model": "SF-4210"},
        page_break_between=False,
        date_str="20261215",
    )
    assert fname == "20957-1+20957-4_TestResults_CZHL260901560801SP_20261215.docx"
    # >3 standards filename fallback
    assert build_combined_filename([sch1, sch4, sch1, sch4], {"report_no": "R1"}, "20261215") == "Multi_TestResults_R1_20261215.docx"

    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        doc = etree.fromstring(z.read("word/document.xml"))
        num = etree.fromstring(z.read("word/numbering.xml"))

    body = doc.find("w:body", NS)
    tbls = body.findall("w:tbl", NS)
    assert len(tbls) == 2
    assert len(tbls[0].findall("w:tr", NS)) == 31
    assert len(tbls[1].findall("w:tr", NS)) == 11

    # Verify sequential headings 1. and 2.
    texts = [_txt(p).strip() for p in body.findall("w:p", NS)]
    assert any(t.startswith("1. Stationary Training Equipment") for t in texts)
    assert any(t.startswith("2. Strength Training Benches") for t in texts)

    # Verify distinct remapped numIds so Block 2 restarts at a)
    num_ids_in_doc = [
        n.get(f"{{{W}}}val")
        for n in body.findall(".//w:numPr/w:numId", NS)
    ]
    assert len(set(num_ids_in_doc)) == 2
    defined_num_ids = {n.get(f"{{{W}}}numId") for n in num.findall("w:num", NS)}
    assert set(num_ids_in_doc).issubset(defined_num_ids)
    assert body.find(".//w:br[@w:type='page']", NS) is None

    # Combined export WITH page_break_between=True
    blob_pb, _ = export_combined_docx(
        [
            ({"standard_id": sch1["schema_id"], "sample": s1, "clause_results": c1}, sch1),
            ({"standard_id": sch4["schema_id"], "sample": s4, "clause_results": c4}, sch4),
        ],
        {"report_no": "CZHL260901560801SP", "sample_model": "SF-4210"},
        page_break_between=True,
        date_str="20261215",
    )
    with zipfile.ZipFile(io.BytesIO(blob_pb)) as z:
        doc_pb = etree.fromstring(z.read("word/document.xml"))
    assert doc_pb.find(".//w:br[@w:type='page']", NS) is not None


def test_v2_api_presets_and_multi_standard_report_lifecycle(tmp_path):
    app = create_app(db_path=str(tmp_path / "v2.db"))
    client = TestClient(app)

    # 1. API Presets CRUD
    r = client.post(
        "/api/settings/api-presets",
        json={"name": "Local Ollama", "base_url": "http://127.0.0.1:11434/v1", "api_key": "", "model": "qwen2.5:14b", "is_active": True},
    )
    assert r.status_code == 200
    pid = r.json()["id"]
    assert len(client.get("/api/settings/api-presets").json()) == 1
    assert client.delete(f"/api/settings/api-presets/{pid}").json()["deleted"] is True

    # 2. Multi-standard report create + export
    r = client.post(
        "/api/reports",
        json={"standard_ids": ["en_iso_20957_1_2024", "en_iso_20957_4_2016"], "report_no": "CZHL260901560801SP", "sample_model": "SF-4210"},
    )
    assert r.status_code == 200
    rep = r.json()
    assert len(rep["standards_data"]) == 2
    exp = client.post(f"/api/reports/{rep['id']}/export")
    assert exp.status_code == 200
    assert "20957-1+20957-4_TestResults_CZHL260901560801SP_" in exp.headers["content-disposition"]
    assert exp.content[:2] == b"PK"


def test_v2_import_scan_and_legacy_doc_generate(tmp_path):
    """Verify 4-step import API: scan combined report + generate with legacy .doc Datasheet (offline fallback)."""
    ref_docx = Path(r"C:\Users\LU\.gemini\antigravity\brain\e6d448fc-5347-44de-beb3-206acd3f528d\.user_uploaded\media_1797342805563_8565b422.docx")
    ds_doc = Path(r"C:\Users\LU\.gemini\antigravity\brain\e6d448fc-5347-44de-beb3-206acd3f528d\.user_uploaded\media_1797342837967_b794175b.doc")
    if not ref_docx.exists():
        return

    app = create_app(db_path=str(tmp_path / "imp.db"))
    client = TestClient(app)

    # Step 1: scan reference report -> splits into 2 independent blocks
    with ref_docx.open("rb") as f:
        r = client.post("/api/standards/import/scan", files={"file": ("CZHL260901560801SP.docx", f, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")})
    assert r.status_code == 200
    data = r.json()
    assert len(data["blocks"]) == 2
    assert "20957-1" in data["blocks"][0]["short_code"]
    assert "20957-4" in data["blocks"][1]["short_code"]

    # Step 2-3: generate schema for block 1 (20957-4) with optional legacy .doc Datasheet (offline mode)
    tmp_schema_id = "test_tmp_20957_4"
    tmp_master = Path(__file__).resolve().parent.parent / "templates" / f"{tmp_schema_id}_master.docx"
    try:
        files = {}
        if ds_doc.exists():
            files["datasheet"] = ("CZHL-DS-BC-045.5.1.doc", ds_doc.read_bytes(), "application/msword")
        g = client.post(
            "/api/standards/import/generate",
            data={"session_id": data["session_id"], "block_index": "1", "target_schema_id": tmp_schema_id, "use_llm": "false"},
            files=files or None,
        )
        assert g.status_code == 200
        gen = g.json()
        assert gen["mode"] == "offline_fallback"
        assert gen["schema"]["short_code"] == "20957-4"
        assert len(gen["schema"]["rows"]) >= 10
        assert tmp_master.exists()
        if ds_doc.exists():
            assert "已解析" in gen["datasheet_status"]
    finally:
        tmp_master.unlink(missing_ok=True)

