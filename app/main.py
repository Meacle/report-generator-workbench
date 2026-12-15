"""FastAPI server for SGS Light Industry Report Generator Workbench V2 (port 8002)."""
from __future__ import annotations

import copy
import json
import os
import tempfile
import threading
import time
import urllib.parse
import uuid
import webbrowser
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.db import ReportDB
from app.doc_converter import extract_document_text
from app.docx_exporter import export_combined_docx
from app.engine import (
    build_note_items,
    build_note_paragraphs,
    build_sample_description_lines,
    evaluate_linkage,
    suggest_bike_type,
)
from app.importer import (
    build_schema_deterministic,
    enrich_schema_with_llm,
    scan_reference_report,
    slice_master_docx,
)
from app.llm_client import fetch_models, test_connection
from app.updater import (
    UpdateJobManager,
    check_for_updates,
    load_update_config,
    read_local_changelog,
    read_local_version,
    save_update_config,
)
from app.schema_loader import (
    BASE_DIR,
    TEMPLATES_DIR,
    delete_schema,
    duplicate_schema,
    list_standards,
    load_schema,
    sanitize_schema_id,
    save_schema,
)

STATIC_DIR = BASE_DIR / "static"


class PreviewPayload(BaseModel):
    standard_id: str = "cfr_1512"
    section_no: str = "1"
    sample: dict[str, Any] = Field(default_factory=dict)


class ReportCreatePayload(BaseModel):
    standard_id: str = "cfr_1512"
    standard_ids: list[str] | None = None
    report_no: str = ""
    sample_model: str = ""
    section_no: str = "1"
    sample: dict[str, Any] | None = None
    clause_results: dict[str, Any] | None = None
    standards_data: list[dict[str, Any]] | None = None


class ReportUpdatePayload(BaseModel):
    report_no: str = ""
    sample_model: str = ""
    section_no: str = "1"
    sample: dict[str, Any] = Field(default_factory=dict)
    clause_results: dict[str, Any] = Field(default_factory=dict)
    standards_data: list[dict[str, Any]] | None = None
    page_break_between: bool = False


class ApiPresetPayload(BaseModel):
    id: str | None = None
    name: str
    base_url: str
    api_key: str = ""
    model: str = ""
    is_active: bool = True


class ApiModelsPayload(BaseModel):
    base_url: str
    api_key: str = ""


class ApiTestPayload(BaseModel):
    base_url: str
    api_key: str = ""
    model: str


class StandardSavePayload(BaseModel):
    schema_data: dict[str, Any]


class StandardDuplicatePayload(BaseModel):
    name: str = ""


class UpdateConfigPayload(BaseModel):
    repo_owner: str
    repo_name: str
    branch: str = "main"


def _open_browser_later(url: str) -> None:
    def _worker() -> None:
        time.sleep(1.0)
        try:
            webbrowser.open(url)
        except Exception:
            pass

    threading.Thread(target=_worker, daemon=True).start()


@asynccontextmanager
async def lifespan(app: FastAPI):
    url = os.environ.get("OPEN_BROWSER", "").strip()
    if url:
        _open_browser_later(url)
    yield


def create_app(db_path: str | None = None) -> FastAPI:
    app = FastAPI(title="SGS Report Generator Workbench V2", version="2.0.0", lifespan=lifespan)
    db = ReportDB(db_path=db_path)
    # Ephemeral in-memory upload cache for 4-step AI Import Wizard (session_id -> {bytes, scan})
    import_sessions: dict[str, dict[str, Any]] = {}

    def _build_default_clauses(schema: dict[str, Any], sample: dict[str, Any]) -> dict[str, Any]:
        evaluated = evaluate_linkage(sample, schema)
        clauses: dict[str, Any] = {}
        for clause_key, info in evaluated.items():
            clauses[clause_key] = {
                "result": info["result"],
                "see_note": bool(info.get("see_note", False)),
                "note_ref": info.get("note_ref"),
                "auto": info["auto"],
                "linked": info["linked"],
                "reason": info["reason"],
                "confirmed": not info["auto"],
            }
        return clauses

    def _init_standard_entry(standard_id: str) -> dict[str, Any]:
        schema = load_schema(standard_id)
        sample = copy.deepcopy(schema["default_sample"])
        return {
            "standard_id": standard_id,
            "sample": sample,
            "clause_results": _build_default_clauses(schema, sample),
        }

    update_manager = UpdateJobManager(root_dir=BASE_DIR, port=8002)

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "version": read_local_version(BASE_DIR), "standards": len(list_standards())}

    # --- One-Click Auto-Update (Zero-Git ZIP) ---

    @app.get("/api/update/config")
    def api_get_update_config() -> dict[str, Any]:
        return {
            "version": read_local_version(BASE_DIR),
            "changelog": read_local_changelog(BASE_DIR),
            "config": load_update_config(BASE_DIR),
        }

    @app.put("/api/update/config")
    def api_save_update_config(payload: UpdateConfigPayload) -> dict[str, Any]:
        cfg = save_update_config(payload.repo_owner, payload.repo_name, payload.branch, root_dir=BASE_DIR)
        return {"config": cfg}

    @app.get("/api/update/check")
    async def api_check_update() -> dict[str, Any]:
        return await run_in_threadpool(check_for_updates, BASE_DIR)

    @app.post("/api/update/apply")
    def api_apply_update() -> dict[str, Any]:
        return update_manager.start()

    @app.get("/api/update/status")
    def api_update_status() -> dict[str, Any]:
        return update_manager.snapshot()

    # --- Standards Library CRUD ---

    @app.get("/api/standards")
    def api_list_standards() -> list[dict[str, Any]]:
        return list_standards()

    @app.get("/api/standards/{standard_id}")
    def api_get_standard(standard_id: str) -> dict[str, Any]:
        try:
            return load_schema(standard_id)
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail=f"Standard not found: {standard_id}")

    @app.post("/api/standards")
    def api_save_standard(payload: StandardSavePayload) -> dict[str, Any]:
        try:
            return save_schema(payload.schema_data)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.put("/api/standards/{standard_id}")
    def api_update_standard(standard_id: str, payload: StandardSavePayload) -> dict[str, Any]:
        data = dict(payload.schema_data)
        data["schema_id"] = standard_id
        try:
            return save_schema(data)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/standards/{standard_id}/duplicate")
    def api_duplicate_standard(standard_id: str, payload: StandardDuplicatePayload | None = None) -> dict[str, Any]:
        try:
            return duplicate_schema(standard_id, payload.name if payload else "")
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail=f"Standard not found: {standard_id}")

    @app.delete("/api/standards/{standard_id}")
    def api_delete_standard(standard_id: str) -> dict[str, bool]:
        try:
            deleted = delete_schema(standard_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        if not deleted:
            raise HTTPException(status_code=404, detail=f"Standard not found: {standard_id}")
        return {"deleted": True}

    # --- 4-Step AI Standard Import Wizard ---

    @app.post("/api/standards/import/scan")
    async def api_import_scan(file: UploadFile = File(...)) -> dict[str, Any]:
        fname = (file.filename or "").lower()
        if not fname.endswith(".docx"):
            raise HTTPException(status_code=400, detail="参考报告必须为 .docx 格式文件")
        raw = await file.read()
        try:
            scanned = scan_reference_report(raw)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        sid = uuid.uuid4().hex[:12]
        # Keep cache bounded to last 10 sessions
        if len(import_sessions) >= 10:
            import_sessions.pop(next(iter(import_sessions)))
        import_sessions[sid] = {"bytes": raw, "filename": file.filename, "blocks": scanned["blocks"]}

        summary_blocks = [
            {
                "block_index": b["block_index"],
                "section_no": b["section_no"],
                "full_title": b["full_title"],
                "code": b["code"],
                "short_code": b["short_code"],
                "suggested_id": b["suggested_id"],
                "scorable_count": b["scorable_count"],
                "readonly_count": b["readonly_count"],
                "ratings": b["ratings"],
                "see_note_format": b["see_note_format"],
                "header_lines": b["header_lines"],
                "note_lines": b["note_lines"],
            }
            for b in scanned["blocks"]
        ]
        return {"session_id": sid, "filename": file.filename, "blocks": summary_blocks}

    @app.post("/api/standards/import/generate")
    async def api_import_generate(
        session_id: str = Form(...),
        block_index: int = Form(...),
        target_schema_id: str = Form(default=""),
        use_llm: bool = Form(default=True),
        datasheet: UploadFile | None = File(default=None),
    ) -> dict[str, Any]:
        sess = import_sessions.get(session_id)
        if not sess:
            raise HTTPException(status_code=404, detail="导入会话已过期，请重新上传参考报告")
        blocks = sess["blocks"]
        if block_index < 0 or block_index >= len(blocks):
            raise HTTPException(status_code=400, detail="无效的标准区块索引")

        block_meta = copy.deepcopy(blocks[block_index])
        schema_id = sanitize_schema_id(target_schema_id or block_meta["suggested_id"])
        block_meta["suggested_id"] = schema_id

        # Extract optional Datasheet text (.docx / .doc via COM / .pdf)
        ds_text = ""
        ds_status = "未上传 Datasheet"
        if datasheet is not None and datasheet.filename:
            suffix = Path(datasheet.filename).suffix.lower()
            tmp_dir = Path(tempfile.mkdtemp(prefix="sgs_ds_"))
            tmp_file = tmp_dir / f"upload{suffix}"
            try:
                tmp_file.write_bytes(await datasheet.read())
                ds_text = await run_in_threadpool(extract_document_text, tmp_file)
                ds_status = f"已解析 {datasheet.filename}（{len(ds_text)} 字符）"
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc))
            finally:
                try:
                    tmp_file.unlink(missing_ok=True)
                    tmp_dir.rmdir()
                except Exception:
                    pass

        # Deterministic XML master slicing
        master_rel = f"templates/{schema_id}_master.docx"
        master_abs = TEMPLATES_DIR / f"{schema_id}_master.docx"
        slice_info = slice_master_docx(sess["bytes"], block_meta, master_abs)

        # Build deterministic base schema, then optionally enrich with LLM
        base_schema = build_schema_deterministic(block_meta, master_rel, datasheet_text=ds_text)
        preset = db.get_active_api_preset() if use_llm else None
        final_schema, mode, detail = await run_in_threadpool(
            enrich_schema_with_llm, base_schema, block_meta, ds_text, preset
        )

        return {
            "schema": final_schema,
            "mode": mode,
            "detail": detail,
            "datasheet_status": ds_status,
            "master_bytes": slice_info["bytes"],
        }

    # --- OpenAI-Compatible API Settings ---

    @app.get("/api/settings/api-presets")
    def api_list_presets() -> list[dict[str, Any]]:
        return db.list_api_presets()

    @app.post("/api/settings/api-presets")
    def api_save_preset(payload: ApiPresetPayload) -> dict[str, Any]:
        return db.save_api_preset(
            name=payload.name,
            base_url=payload.base_url,
            api_key=payload.api_key,
            model=payload.model,
            preset_id=payload.id,
            is_active=payload.is_active,
        )

    @app.put("/api/settings/api-presets/{preset_id}/activate")
    def api_activate_preset(preset_id: str) -> dict[str, bool]:
        if not db.activate_api_preset(preset_id):
            raise HTTPException(status_code=404, detail="预设不存在")
        return {"activated": True}

    @app.delete("/api/settings/api-presets/{preset_id}")
    def api_delete_preset(preset_id: str) -> dict[str, bool]:
        if not db.delete_api_preset(preset_id):
            raise HTTPException(status_code=404, detail="预设不存在")
        return {"deleted": True}

    @app.post("/api/settings/api-presets/models")
    async def api_fetch_models(payload: ApiModelsPayload) -> dict[str, Any]:
        try:
            models = await run_in_threadpool(fetch_models, payload.base_url, payload.api_key)
            return {"models": models}
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"拉取模型列表失败: {exc}")

    @app.post("/api/settings/api-presets/test")
    async def api_test_preset(payload: ApiTestPayload) -> dict[str, Any]:
        try:
            return await run_in_threadpool(test_connection, payload.base_url, payload.api_key, payload.model)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"连通性测试失败: {exc}")

    # --- Preview & Multi-Standard Reports CRUD + Export ---

    @app.post("/api/preview")
    def api_preview(payload: PreviewPayload) -> dict[str, Any]:
        try:
            schema = load_schema(payload.standard_id)
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail=f"Standard not found: {payload.standard_id}")

        desc_lines = build_sample_description_lines(payload.sample, schema)
        note_items = build_note_items(payload.sample, schema=schema)
        note_lines = build_note_paragraphs(payload.sample, schema=schema)
        linkage = evaluate_linkage(payload.sample, schema)
        suggested_type = (
            suggest_bike_type(payload.sample.get("max_saddle_height"))
            if schema.get("engine_mode", "cfr_1512") == "cfr_1512"
            else None
        )
        sec = (payload.section_no or schema.get("default_section_no", "1")).strip().rstrip(".")
        heading = f"{sec}. {schema['full_title']}" if sec else schema["full_title"]

        return {
            "section_heading": heading,
            "header_position": schema.get("header_position", "before_title"),
            "description_lines": desc_lines,
            "note_items": note_items,
            "note_paragraphs": note_lines,
            "linkage": linkage,
            "suggested_bike_type": suggested_type,
        }

    @app.get("/api/reports")
    def api_list_reports(
        q: str = Query(default=""),
        standard_id: str = Query(default=""),
    ) -> list[dict[str, Any]]:
        return db.list_reports(q=q, standard_id=standard_id)

    @app.post("/api/reports")
    def api_create_report(payload: ReportCreatePayload) -> dict[str, Any]:
        std_ids = payload.standard_ids if payload.standard_ids else [payload.standard_id]
        try:
            if payload.standards_data:
                stds_data = payload.standards_data
                first = stds_data[0]
                primary_id = first["standard_id"]
                primary_sample = first["sample"]
                primary_clauses = first["clause_results"]
            elif len(std_ids) == 1 and (payload.sample is not None or payload.clause_results is not None):
                primary_id = std_ids[0]
                schema = load_schema(primary_id)
                primary_sample = copy.deepcopy(payload.sample) if payload.sample is not None else copy.deepcopy(schema["default_sample"])
                primary_clauses = (
                    payload.clause_results
                    if payload.clause_results is not None
                    else _build_default_clauses(schema, primary_sample)
                )
                stds_data = [{"standard_id": primary_id, "sample": primary_sample, "clause_results": primary_clauses}]
            else:
                stds_data = [_init_standard_entry(sid) for sid in std_ids]
                primary_id = stds_data[0]["standard_id"]
                primary_sample = stds_data[0]["sample"]
                primary_clauses = stds_data[0]["clause_results"]
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

        return db.create_report(
            standard_id=primary_id,
            report_no=payload.report_no,
            sample_model=payload.sample_model,
            section_no=payload.section_no or "1",
            sample=primary_sample,
            clause_results=primary_clauses,
            standards_data=stds_data,
        )

    @app.get("/api/reports/{report_id}")
    def api_get_report(report_id: str) -> dict[str, Any]:
        item = db.get_report(report_id)
        if not item:
            raise HTTPException(status_code=404, detail="Report not found")
        return item

    @app.put("/api/reports/{report_id}")
    def api_update_report(report_id: str, payload: ReportUpdatePayload) -> dict[str, Any]:
        updated = db.update_report(
            report_id=report_id,
            report_no=payload.report_no,
            sample_model=payload.sample_model,
            section_no=payload.section_no,
            sample=payload.sample,
            clause_results=payload.clause_results,
            standards_data=payload.standards_data,
        )
        if not updated:
            raise HTTPException(status_code=404, detail="Report not found")
        return updated

    @app.post("/api/reports/{report_id}/duplicate")
    def api_duplicate_report(report_id: str) -> dict[str, Any]:
        dup = db.duplicate_report(report_id)
        if not dup:
            raise HTTPException(status_code=404, detail="Report not found")
        return dup

    @app.delete("/api/reports/{report_id}")
    def api_delete_report(report_id: str) -> dict[str, bool]:
        if not db.delete_report(report_id):
            raise HTTPException(status_code=404, detail="Report not found")
        return {"deleted": True}

    @app.post("/api/reports/{report_id}/export")
    def api_export_report(report_id: str, payload: ReportUpdatePayload | None = None) -> Response:
        page_break = False
        if payload is not None:
            page_break = bool(payload.page_break_between)
            report = db.update_report(
                report_id=report_id,
                report_no=payload.report_no,
                sample_model=payload.sample_model,
                section_no=payload.section_no,
                sample=payload.sample,
                clause_results=payload.clause_results,
                standards_data=payload.standards_data,
            )
        else:
            report = db.get_report(report_id)
        if not report:
            raise HTTPException(status_code=404, detail="Report not found")

        stds_data = report.get("standards_data") or [
            {"standard_id": report["standard_id"], "sample": report["sample"], "clause_results": report["clause_results"]}
        ]
        items = [(entry, load_schema(entry["standard_id"])) for entry in stds_data]
        report_meta = {
            "report_no": report["report_no"],
            "sample_model": report["sample_model"],
            "section_no": report["section_no"],
        }
        docx_bytes, filename = export_combined_docx(items, report_meta, page_break_between=page_break)
        db.mark_exported(report_id, filename)

        ascii_fallback = filename.encode("ascii", "ignore").decode("ascii") or "TestResults.docx"
        utf8_quoted = urllib.parse.quote(filename)
        headers = {
            "Content-Disposition": f'attachment; filename="{ascii_fallback}"; filename*=UTF-8\'\'{utf8_quoted}',
            "X-Export-Filename": utf8_quoted,
        }
        return Response(
            content=docx_bytes,
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            headers=headers,
        )

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/")
    def root_page() -> FileResponse:
        launch_file = STATIC_DIR / "launch.html"
        if launch_file.exists():
            return FileResponse(launch_file)
        index_file = STATIC_DIR / "index.html"
        if not index_file.exists():
            raise HTTPException(status_code=404, detail="Frontend not built yet")
        return FileResponse(index_file)

    @app.get("/launch")
    def launch_page() -> FileResponse:
        launch_file = STATIC_DIR / "launch.html"
        if not launch_file.exists():
            raise HTTPException(status_code=404, detail="Launch page not built yet")
        return FileResponse(launch_file)

    @app.get("/workbench")
    def workbench_page() -> FileResponse:
        index_file = STATIC_DIR / "index.html"
        if not index_file.exists():
            raise HTTPException(status_code=404, detail="Frontend not built yet")
        return FileResponse(index_file)

    return app


app = create_app()
