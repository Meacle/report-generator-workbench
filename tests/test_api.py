"""API integration tests for report workbench CRUD, preview, duplicate, and export."""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import create_app


def test_full_report_api_lifecycle(tmp_path):
    app = create_app(db_path=str(tmp_path / "test_workbench.db"))
    client = TestClient(app)

    # 1. Standards catalog
    r = client.get("/api/standards")
    assert r.status_code == 200
    stds = r.json()
    assert len(stds) >= 1
    assert stds[0]["schema_id"] == "cfr_1512"
    assert stds[0]["scorable_count"] == 79

    # 2. Create report
    r = client.post("/api/reports", json={"standard_id": "cfr_1512", "report_no": "CZHL26001", "sample_model": "M-275"})
    assert r.status_code == 200
    created = r.json()
    rid = created["id"]
    assert created["report_no"] == "CZHL26001"
    assert created["clause_results"]["5.b.6"]["result"] == "NA"
    assert created["clause_results"]["1"]["result"] == "-"

    # 3. Preview with rear-only brake + split artwork (instructions + package)
    sample = created["sample"]
    sample["front_brakes"] = []
    sample["rear_brakes"] = ["Back pedal brake"]
    sample["artwork"] = {"instructions": True, "labels": False, "package": True}
    r = client.post("/api/preview", json={"standard_id": "cfr_1512", "section_no": "1", "sample": sample})
    assert r.status_code == 200
    pv = r.json()
    assert "Brakes: Back pedal brake was equipped on rear." in pv["description_lines"]
    assert pv["note_paragraphs"] == ["Note: Only artwork of instructions and package was provided."]

    # 4. Autosave update
    created["clause_results"]["4.a"]["result"] = "Fail"
    created["clause_results"]["4.a"]["confirmed"] = True
    r = client.put(
        f"/api/reports/{rid}",
        json={
            "report_no": "CZHL26001",
            "sample_model": "M-275",
            "section_no": "1",
            "sample": sample,
            "clause_results": created["clause_results"],
        },
    )
    assert r.status_code == 200
    assert r.json()["clause_results"]["4.a"]["result"] == "Fail"

    # 5. Duplicate
    r = client.post(f"/api/reports/{rid}/duplicate")
    assert r.status_code == 200
    dup = r.json()
    assert dup["id"] != rid
    assert dup["report_no"] == ""
    assert dup["sample_model"] == "M-275 (Copy)"

    # 6. Search history
    r = client.get("/api/reports", params={"q": "CZHL26001"})
    assert r.status_code == 200
    assert len(r.json()) == 1

    # 7. Export binary .docx
    r = client.post(f"/api/reports/{rid}/export")
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    assert "16CFR1512_TestResults_CZHL26001_" in r.headers["content-disposition"]
    assert r.content[:2] == b"PK"

    # Status updated to exported
    r = client.get(f"/api/reports/{rid}")
    assert r.json()["status"] == "exported"

    # 8. Delete duplicate
    r = client.delete(f"/api/reports/{dup['id']}")
    assert r.status_code == 200
    assert r.json()["deleted"] is True
