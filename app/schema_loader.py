"""Schema loader for multi-standard report generation."""
from __future__ import annotations

import copy
import json
import re
import shutil
from functools import lru_cache
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent
SCHEMAS_DIR = BASE_DIR / "schemas"
TEMPLATES_DIR = BASE_DIR / "templates"


def sanitize_schema_id(raw: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", (raw or "").strip().lower()).strip("_")
    return slug or "custom_standard"


@lru_cache(maxsize=64)
def load_schema(standard_id: str) -> dict[str, Any]:
    path = SCHEMAS_DIR / f"{standard_id}.json"
    if not path.exists():
        raise FileNotFoundError(f"Unknown standard schema: {standard_id}")
    return json.loads(path.read_text(encoding="utf-8"))


def list_standards() -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if not SCHEMAS_DIR.exists():
        return items
    for p in sorted(SCHEMAS_DIR.glob("*.json")):
        data = load_schema(p.stem)
        items.append({
            "schema_id": data["schema_id"],
            "code": data["code"],
            "short_code": data.get("short_code") or data["code"],
            "name": data["name"],
            "full_title": data["full_title"],
            "engine_mode": data.get("engine_mode", "cfr_1512"),
            "region": data.get("region", ""),
            "category": data.get("category", ""),
            "default_section_no": data.get("default_section_no", "1"),
            "builtin": bool(data.get("builtin", p.stem == "cfr_1512")),
            "scorable_count": sum(1 for r in data.get("rows", []) if r.get("row_type") == "clause"),
        })
    return items


def save_schema(schema: dict[str, Any]) -> dict[str, Any]:
    sid = sanitize_schema_id(schema.get("schema_id") or schema.get("code") or "custom")
    schema["schema_id"] = sid
    SCHEMAS_DIR.mkdir(parents=True, exist_ok=True)
    path = SCHEMAS_DIR / f"{sid}.json"
    path.write_text(json.dumps(schema, ensure_ascii=False, indent=2), encoding="utf-8")
    clear_schema_cache()
    return load_schema(sid)


def duplicate_schema(source_id: str, new_name: str = "") -> dict[str, Any]:
    src = copy.deepcopy(load_schema(source_id))
    base_id = f"{source_id}_copy"
    new_id = base_id
    idx = 2
    while (SCHEMAS_DIR / f"{new_id}.json").exists():
        new_id = f"{base_id}_{idx}"
        idx += 1
    src["schema_id"] = new_id
    src["builtin"] = False
    src["name"] = new_name.strip() or f"{src['name']} (Copy)"
    # Clone master template file so edits/deletes stay isolated
    src_master = BASE_DIR / src["master_template"]
    if src_master.exists():
        dst_master = TEMPLATES_DIR / f"{new_id}_master.docx"
        shutil.copy2(src_master, dst_master)
        src["master_template"] = f"templates/{new_id}_master.docx"
    return save_schema(src)


def delete_schema(standard_id: str) -> bool:
    if standard_id == "cfr_1512":
        raise ValueError("内置核心标准 16 CFR 1512 不可删除")
    path = SCHEMAS_DIR / f"{standard_id}.json"
    if not path.exists():
        return False
    data = load_schema(standard_id)
    path.unlink(missing_ok=True)
    # Remove dedicated master template if not shared by another schema
    master_rel = data.get("master_template", "")
    clear_schema_cache()
    if master_rel:
        still_used = any(
            load_schema(p.stem).get("master_template") == master_rel
            for p in SCHEMAS_DIR.glob("*.json")
        )
        if not still_used:
            (BASE_DIR / master_rel).unlink(missing_ok=True)
    return True


def clear_schema_cache() -> None:
    load_schema.cache_clear()
