"""SQLite persistence layer for report drafts, history, and export logs."""
from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.schema_loader import BASE_DIR

DEFAULT_DB_PATH = BASE_DIR / "data" / "report_workbench.db"


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


class ReportDB:
    def __init__(self, db_path: Path | str | None = None) -> None:
        self.db_path = Path(db_path) if db_path else DEFAULT_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS reports (
                    id TEXT PRIMARY KEY,
                    standard_id TEXT NOT NULL,
                    report_no TEXT NOT NULL DEFAULT '',
                    sample_model TEXT NOT NULL DEFAULT '',
                    section_no TEXT NOT NULL DEFAULT '1',
                    status TEXT NOT NULL DEFAULT 'draft',
                    sample_json TEXT NOT NULL,
                    clauses_json TEXT NOT NULL,
                    standards_json TEXT NOT NULL DEFAULT '',
                    exported_filename TEXT NOT NULL DEFAULT '',
                    exported_at TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_reports_updated ON reports(updated_at DESC);
                CREATE INDEX IF NOT EXISTS idx_reports_standard ON reports(standard_id);

                CREATE TABLE IF NOT EXISTS api_presets (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    base_url TEXT NOT NULL,
                    api_key TEXT NOT NULL DEFAULT '',
                    model TEXT NOT NULL DEFAULT '',
                    is_active INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            # Non-breaking migration for existing V1 databases
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(reports)").fetchall()}
            if "standards_json" not in cols:
                conn.execute("ALTER TABLE reports ADD COLUMN standards_json TEXT NOT NULL DEFAULT ''")

    def _row_to_dict(self, row: sqlite3.Row, include_payload: bool = True) -> dict[str, Any]:
        item: dict[str, Any] = {
            "id": row["id"],
            "standard_id": row["standard_id"],
            "report_no": row["report_no"],
            "sample_model": row["sample_model"],
            "section_no": row["section_no"],
            "status": row["status"],
            "exported_filename": row["exported_filename"],
            "exported_at": row["exported_at"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
        if include_payload:
            item["sample"] = json.loads(row["sample_json"])
            item["clause_results"] = json.loads(row["clauses_json"])
            raw_stds = row["standards_json"] if "standards_json" in row.keys() else ""
            if raw_stds:
                item["standards_data"] = json.loads(raw_stds)
            else:
                item["standards_data"] = [
                    {
                        "standard_id": row["standard_id"],
                        "sample": item["sample"],
                        "clause_results": item["clause_results"],
                    }
                ]
        else:
            raw_stds = row["standards_json"] if "standards_json" in row.keys() else ""
            if raw_stds:
                stds = json.loads(raw_stds)
                item["standard_ids"] = [s.get("standard_id", "") for s in stds]
            else:
                item["standard_ids"] = [row["standard_id"]]
            clauses = json.loads(row["clauses_json"])
            total = len(clauses)
            confirmed = sum(1 for v in clauses.values() if isinstance(v, dict) and v.get("confirmed"))
            non_pass = sum(
                1
                for v in clauses.values()
                if isinstance(v, dict) and v.get("result") not in ("Pass", "-", "")
            )
            item["summary"] = {"total": total, "confirmed": confirmed, "non_pass": non_pass}
        return item

    def list_reports(self, q: str = "", standard_id: str = "") -> list[dict[str, Any]]:
        sql = "SELECT * FROM reports WHERE 1=1"
        params: list[Any] = []
        if standard_id:
            sql += " AND standard_id = ?"
            params.append(standard_id)
        if q.strip():
            like = f"%{q.strip()}%"
            sql += " AND (report_no LIKE ? OR sample_model LIKE ? OR exported_filename LIKE ?)"
            params.extend([like, like, like])
        sql += " ORDER BY updated_at DESC LIMIT 200"
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row_to_dict(r, include_payload=False) for r in rows]

    def get_report(self, report_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM reports WHERE id = ?", (report_id,)).fetchone()
        return self._row_to_dict(row, include_payload=True) if row else None

    def create_report(
        self,
        standard_id: str,
        report_no: str,
        sample_model: str,
        section_no: str,
        sample: dict[str, Any],
        clause_results: dict[str, Any],
        standards_data: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        rid = uuid.uuid4().hex[:12]
        now = _now_iso()
        stds_payload = standards_data or [
            {"standard_id": standard_id, "sample": sample, "clause_results": clause_results}
        ]
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO reports (
                    id, standard_id, report_no, sample_model, section_no, status,
                    sample_json, clauses_json, standards_json, exported_filename, exported_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, 'draft', ?, ?, ?, '', '', ?, ?)
                """,
                (
                    rid,
                    standard_id,
                    report_no.strip(),
                    sample_model.strip(),
                    section_no.strip() or "1",
                    json.dumps(sample, ensure_ascii=False),
                    json.dumps(clause_results, ensure_ascii=False),
                    json.dumps(stds_payload, ensure_ascii=False),
                    now,
                    now,
                ),
            )
        return self.get_report(rid)  # type: ignore[return-value]

    def update_report(
        self,
        report_id: str,
        report_no: str,
        sample_model: str,
        section_no: str,
        sample: dict[str, Any],
        clause_results: dict[str, Any],
        standards_data: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any] | None:
        now = _now_iso()
        with self._connect() as conn:
            if standards_data is not None and len(standards_data) > 0:
                first = standards_data[0]
                primary_std = first.get("standard_id") or ""
                primary_sample = first.get("sample") or sample
                primary_clauses = first.get("clause_results") or clause_results
                cur = conn.execute(
                    """
                    UPDATE reports
                    SET standard_id = COALESCE(NULLIF(?, ''), standard_id),
                        report_no = ?, sample_model = ?, section_no = ?,
                        sample_json = ?, clauses_json = ?, standards_json = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        primary_std,
                        report_no.strip(),
                        sample_model.strip(),
                        section_no.strip() or "1",
                        json.dumps(primary_sample, ensure_ascii=False),
                        json.dumps(primary_clauses, ensure_ascii=False),
                        json.dumps(standards_data, ensure_ascii=False),
                        now,
                        report_id,
                    ),
                )
            else:
                cur = conn.execute(
                    """
                    UPDATE reports
                    SET report_no = ?, sample_model = ?, section_no = ?,
                        sample_json = ?, clauses_json = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        report_no.strip(),
                        sample_model.strip(),
                        section_no.strip() or "1",
                        json.dumps(sample, ensure_ascii=False),
                        json.dumps(clause_results, ensure_ascii=False),
                        now,
                        report_id,
                    ),
                )
            if cur.rowcount == 0:
                return None
        return self.get_report(report_id)

    def mark_exported(self, report_id: str, filename: str) -> dict[str, Any] | None:
        now = _now_iso()
        with self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE reports
                SET status = 'exported', exported_filename = ?, exported_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (filename, now, now, report_id),
            )
            if cur.rowcount == 0:
                return None
        return self.get_report(report_id)

    def duplicate_report(self, report_id: str) -> dict[str, Any] | None:
        src = self.get_report(report_id)
        if not src:
            return None
        base_model = src["sample_model"]
        new_model = f"{base_model} (Copy)" if base_model else ""
        return self.create_report(
            standard_id=src["standard_id"],
            report_no="",
            sample_model=new_model,
            section_no=src["section_no"],
            sample=src["sample"],
            clause_results=src["clause_results"],
            standards_data=src.get("standards_data"),
        )

    def delete_report(self, report_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM reports WHERE id = ?", (report_id,))
            return cur.rowcount > 0

    # --- OpenAI-compatible API Presets ---

    def list_api_presets(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM api_presets ORDER BY is_active DESC, updated_at DESC").fetchall()
        return [
            {
                "id": r["id"],
                "name": r["name"],
                "base_url": r["base_url"],
                "api_key": r["api_key"],
                "model": r["model"],
                "is_active": bool(r["is_active"]),
                "updated_at": r["updated_at"],
            }
            for r in rows
        ]

    def get_active_api_preset(self) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM api_presets WHERE is_active = 1 LIMIT 1").fetchone()
        if not row:
            return None
        return {
            "id": row["id"],
            "name": row["name"],
            "base_url": row["base_url"],
            "api_key": row["api_key"],
            "model": row["model"],
            "is_active": True,
        }

    def save_api_preset(
        self,
        name: str,
        base_url: str,
        api_key: str,
        model: str,
        preset_id: str | None = None,
        is_active: bool = True,
    ) -> dict[str, Any]:
        now = _now_iso()
        pid = preset_id or uuid.uuid4().hex[:10]
        with self._connect() as conn:
            if is_active:
                conn.execute("UPDATE api_presets SET is_active = 0")
            exists = conn.execute("SELECT 1 FROM api_presets WHERE id = ?", (pid,)).fetchone()
            if exists:
                conn.execute(
                    """
                    UPDATE api_presets
                    SET name = ?, base_url = ?, api_key = ?, model = ?, is_active = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (name.strip(), base_url.strip(), api_key.strip(), model.strip(), 1 if is_active else 0, now, pid),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO api_presets (id, name, base_url, api_key, model, is_active, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (pid, name.strip(), base_url.strip(), api_key.strip(), model.strip(), 1 if is_active else 0, now, now),
                )
        return next(p for p in self.list_api_presets() if p["id"] == pid)

    def activate_api_preset(self, preset_id: str) -> bool:
        with self._connect() as conn:
            conn.execute("UPDATE api_presets SET is_active = 0")
            cur = conn.execute("UPDATE api_presets SET is_active = 1 WHERE id = ?", (preset_id,))
            return cur.rowcount > 0

    def delete_api_preset(self, preset_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM api_presets WHERE id = ?", (preset_id,))
            return cur.rowcount > 0
