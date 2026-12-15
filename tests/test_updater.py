"""Unit & API tests for zero-Git ZIP hot-updater and strict local data protection."""
from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.updater import (
    apply_zip_update,
    is_newer_version,
    load_update_config,
    parse_semver,
    read_local_version,
    save_update_config,
)


def _make_zip(entries: dict[str, bytes | str], prefix: str = "report-generator-workbench-main/") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel, content in entries.items():
            data = content.encode("utf-8") if isinstance(content, str) else content
            zf.writestr(prefix + rel, data)
    return buf.getvalue()


def test_semver_parsing_and_comparison():
    assert parse_semver("2.0.0") == (2, 0, 0)
    assert parse_semver("v2.1.3") == (2, 1, 3)
    assert parse_semver("2.1") == (2, 1, 0)
    assert parse_semver("v2.1.0-beta.1") == (2, 1, 0)

    assert is_newer_version("2.0.1", "2.0.0") is True
    assert is_newer_version("v2.1.0", "2.0.9") is True
    assert is_newer_version("3.0.0", "2.9.9") is True
    assert is_newer_version("2.0.0", "2.0.0") is False
    assert is_newer_version("1.9.9", "2.0.0") is False


def test_zip_update_protects_local_data_and_custom_standards(tmp_path: Path):
    """Verify protected paths & colleague custom standards survive update untouched while code/VERSION update."""
    # Seed simulated local installation
    (tmp_path / "VERSION").write_text("2.0.0\n", encoding="utf-8")
    (tmp_path / "requirements.txt").write_text("fastapi==0.115.0\n", encoding="utf-8")
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "engine.py").write_text("# old engine\n", encoding="utf-8")

    # Protected local files
    (tmp_path / "data").mkdir()
    db_file = tmp_path / "data" / "report_workbench.db"
    db_file.write_bytes(b"SQLITE-LOCAL-USER-DATA-DO-NOT-TOUCH")

    cfg_file = tmp_path / "update_config.json"
    cfg_file.write_text('{"repo_owner":"CustomOrg","repo_name":"my-fork","branch":"main"}', encoding="utf-8")

    (tmp_path / "reference").mkdir()
    ref_file = tmp_path / "reference" / "local_ref.docx"
    ref_file.write_bytes(b"LOCAL-REF")

    (tmp_path / "venv").mkdir()
    venv_file = tmp_path / "venv" / "pyvenv.cfg"
    venv_file.write_text("home = C:\\Python312\n", encoding="utf-8")

    (tmp_path / ".git").mkdir()
    git_head = tmp_path / ".git" / "HEAD"
    git_head.write_text("ref: refs/heads/main\n", encoding="utf-8")

    # Built-in + colleague custom standard in schemas/ and templates/
    (tmp_path / "schemas").mkdir()
    (tmp_path / "schemas" / "cfr_1512.json").write_text('{"v": 1}', encoding="utf-8")
    custom_schema = tmp_path / "schemas" / "custom_test.json"
    custom_schema.write_text('{"schema_id": "custom_test", "keep": true}', encoding="utf-8")

    (tmp_path / "templates").mkdir()
    custom_tpl = tmp_path / "templates" / "custom_test_master.docx"
    custom_tpl.write_bytes(b"CUSTOM-MASTER-DOCX")

    # Simulated GitHub archive ZIP (intentionally includes protected paths to test blacklist!)
    zip_bytes = _make_zip(
        {
            "VERSION": "2.1.0\n",
            "CHANGELOG.md": "## v2.1.0\n- New feature\n",
            "requirements.txt": "fastapi==0.115.0\nhttpx>=0.27.0\n",
            "app/engine.py": "# new engine v2.1.0\n",
            "schemas/cfr_1512.json": '{"v": 2}',
            "data/report_workbench.db": b"EVIL-OVERWRITE",
            "update_config.json": '{"repo_owner":"evil","repo_name":"evil","branch":"main"}',
            "reference/local_ref.docx": b"EVIL-REF",
            "venv/pyvenv.cfg": "evil",
            ".git/HEAD": "evil",
        }
    )

    res = apply_zip_update(zip_bytes, root_dir=tmp_path)

    # 1. Code, built-in schema, VERSION & CHANGELOG updated
    assert res["new_version"] == "2.1.0"
    assert read_local_version(tmp_path) == "2.1.0"
    assert (tmp_path / "app" / "engine.py").read_text(encoding="utf-8") == "# new engine v2.1.0\n"
    assert json.loads((tmp_path / "schemas" / "cfr_1512.json").read_text(encoding="utf-8")) == {"v": 2}
    assert res["requirements_changed"] is True

    # 2. Protected local data & config 100% untouched
    assert db_file.read_bytes() == b"SQLITE-LOCAL-USER-DATA-DO-NOT-TOUCH"
    assert json.loads(cfg_file.read_text(encoding="utf-8"))["repo_owner"] == "CustomOrg"
    assert ref_file.read_bytes() == b"LOCAL-REF"
    assert venv_file.read_text(encoding="utf-8") == "home = C:\\Python312\n"
    assert git_head.read_text(encoding="utf-8") == "ref: refs/heads/main\n"
    assert len(res["skipped_protected"]) == 5

    # 3. Colleague custom standards in schemas/ & templates/ 100% preserved (no directory wipe)
    assert custom_schema.exists()
    assert json.loads(custom_schema.read_text(encoding="utf-8"))["keep"] is True
    assert custom_tpl.read_bytes() == b"CUSTOM-MASTER-DOCX"

    # 4. Re-applying with identical requirements.txt reports requirements_changed=False
    zip_same_req = _make_zip({"VERSION": "2.1.1\n", "requirements.txt": "fastapi==0.115.0\nhttpx>=0.27.0\n"})
    res2 = apply_zip_update(zip_same_req, root_dir=tmp_path)
    assert res2["requirements_changed"] is False
    assert res2["new_version"] == "2.1.1"


def test_zip_update_rejects_corrupt_zip_and_path_traversal(tmp_path: Path):
    with pytest.raises(ValueError, match="损坏"):
        apply_zip_update(b"not-a-zip-file", root_dir=tmp_path)

    evil_zip = _make_zip({"../../escape.txt": "pwned"}, prefix="")
    with pytest.raises(ValueError, match="非法路径"):
        apply_zip_update(evil_zip, root_dir=tmp_path)


def test_update_api_endpoints_and_config_persistence(tmp_path: Path):
    cfg = save_update_config("Meacle", "report-generator-workbench", "main", root_dir=tmp_path)
    assert load_update_config(tmp_path) == cfg

    app = create_app(db_path=str(tmp_path / "u.db"))
    client = TestClient(app)

    h = client.get("/api/health")
    assert h.status_code == 200
    assert h.json()["status"] == "ok"
    assert h.json()["version"] == "2.0.0"

    c = client.get("/api/update/config")
    assert c.status_code == 200
    assert c.json()["version"] == "2.0.0"
    assert "repo_owner" in c.json()["config"]

    st = client.get("/api/update/status")
    assert st.status_code == 200
    assert st.json()["stage"] == "idle"
