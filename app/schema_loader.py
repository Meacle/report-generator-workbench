"""Schema loader for multi-standard report generation."""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent
SCHEMAS_DIR = BASE_DIR / "schemas"


@lru_cache(maxsize=32)
def load_schema(standard_id: str) -> dict[str, Any]:
    path = SCHEMAS_DIR / f"{standard_id}.json"
    if not path.exists():
        raise FileNotFoundError(f"Unknown standard schema: {standard_id}")
    data = json.loads(path.read_text(encoding="utf-8"))
    return data


def list_standards() -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if not SCHEMAS_DIR.exists():
        return items
    for p in sorted(SCHEMAS_DIR.glob("*.json")):
        data = load_schema(p.stem)
        items.append({
            "schema_id": data["schema_id"],
            "code": data["code"],
            "name": data["name"],
            "full_title": data["full_title"],
            "region": data.get("region", ""),
            "category": data.get("category", ""),
            "default_section_no": data.get("default_section_no", "1"),
            "scorable_count": sum(1 for r in data["rows"] if r["row_type"] == "clause"),
        })
    return items


def clear_schema_cache() -> None:
    load_schema.cache_clear()
