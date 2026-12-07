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
                    exported_filename TEXT NOT NULL DEFAULT '',
                    exported_at TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_reports_updated ON reports(updated_at DESC);
                CREATE INDEX IF NOT EXISTS idx_reports_standard ON reports(standard_id);
                """
            )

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
        else:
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
    ) -> dict[str, Any]:
        rid = uuid.uuid4().hex[:12]
        now = _now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO reports (
                    id, standard_id, report_no, sample_model, section_no, status,
                    sample_json, clauses_json, exported_filename, exported_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, 'draft', ?, ?, '', '', ?, ?)
                """,
                (
                    rid,
                    standard_id,
                    report_no.strip(),
                    sample_model.strip(),
                    section_no.strip() or "1",
                    json.dumps(sample, ensure_ascii=False),
                    json.dumps(clause_results, ensure_ascii=False),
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
    ) -> dict[str, Any] | None:
        now = _now_iso()
        with self._connect() as conn:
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
        )

    def delete_report(self, report_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM reports WHERE id = ?", (report_id,))
            return cur.rowcount > 0
