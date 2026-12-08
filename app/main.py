"""FastAPI server for SGS Light Industry Report Generator Workbench (port 8002)."""
from __future__ import annotations

import copy
import os
import threading
import time
import urllib.parse
import webbrowser
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.db import ReportDB
from app.docx_exporter import export_report_docx
from app.engine import (
    build_note_items,
    build_note_paragraphs,
    build_sample_description_lines,
    evaluate_linkage,
    suggest_bike_type,
)
from app.schema_loader import BASE_DIR, list_standards, load_schema

STATIC_DIR = BASE_DIR / "static"


class PreviewPayload(BaseModel):
    standard_id: str = "cfr_1512"
    section_no: str = "1"
    sample: dict[str, Any] = Field(default_factory=dict)


class ReportCreatePayload(BaseModel):
    standard_id: str = "cfr_1512"
    report_no: str = ""
    sample_model: str = ""
    section_no: str = "1"
    sample: dict[str, Any] | None = None
    clause_results: dict[str, Any] | None = None


class ReportUpdatePayload(BaseModel):
    report_no: str = ""
    sample_model: str = ""
    section_no: str = "1"
    sample: dict[str, Any] = Field(default_factory=dict)
    clause_results: dict[str, Any] = Field(default_factory=dict)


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
    app = FastAPI(title="SGS Report Generator Workbench", version="1.0.0", lifespan=lifespan)
    db = ReportDB(db_path=db_path)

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

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "standards": len(list_standards())}

    @app.get("/api/standards")
    def api_list_standards() -> list[dict[str, Any]]:
        return list_standards()

    @app.get("/api/standards/{standard_id}")
    def api_get_standard(standard_id: str) -> dict[str, Any]:
        try:
            return load_schema(standard_id)
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail=f"Standard not found: {standard_id}")

    @app.post("/api/preview")
    def api_preview(payload: PreviewPayload) -> dict[str, Any]:
        try:
            schema = load_schema(payload.standard_id)
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail=f"Standard not found: {payload.standard_id}")

        desc_lines = build_sample_description_lines(payload.sample, schema)
        note_items = build_note_items(payload.sample)
        note_lines = build_note_paragraphs(payload.sample)
        linkage = evaluate_linkage(payload.sample, schema)
        suggested_type = suggest_bike_type(payload.sample.get("max_saddle_height"))
        sec = (payload.section_no or schema.get("default_section_no", "1")).strip().rstrip(".")
        heading = f"{sec}. {schema['full_title']}" if sec else schema["full_title"]

        return {
            "section_heading": heading,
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
        try:
            schema = load_schema(payload.standard_id)
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail=f"Standard not found: {payload.standard_id}")

        sample = copy.deepcopy(payload.sample) if payload.sample is not None else copy.deepcopy(schema["default_sample"])
        clause_results = (
            payload.clause_results
            if payload.clause_results is not None
            else _build_default_clauses(schema, sample)
        )
        return db.create_report(
            standard_id=payload.standard_id,
            report_no=payload.report_no,
            sample_model=payload.sample_model,
            section_no=payload.section_no or schema.get("default_section_no", "1"),
            sample=sample,
            clause_results=clause_results,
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
        if payload is not None:
            report = db.update_report(
                report_id=report_id,
                report_no=payload.report_no,
                sample_model=payload.sample_model,
                section_no=payload.section_no,
                sample=payload.sample,
                clause_results=payload.clause_results,
            )
        else:
            report = db.get_report(report_id)
        if not report:
            raise HTTPException(status_code=404, detail="Report not found")

        schema = load_schema(report["standard_id"])
        docx_bytes, filename = export_report_docx(report, schema)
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
