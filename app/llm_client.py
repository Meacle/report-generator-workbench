"""Lightweight OpenAI-compatible HTTP client using already-installed httpx."""
from __future__ import annotations

import json
import re
from typing import Any

import httpx


def _normalize_base_url(base_url: str) -> str:
    url = (base_url or "").strip().rstrip("/")
    if not url:
        raise ValueError("Base URL 不能为空")
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    return url


def _headers(api_key: str) -> dict[str, str]:
    hdrs = {"Content-Type": "application/json"}
    key = (api_key or "").strip()
    if key:
        hdrs["Authorization"] = f"Bearer {key}"
    return hdrs


def fetch_models(base_url: str, api_key: str, timeout: float = 15.0) -> list[str]:
    """Fetch model IDs from OpenAI-compatible GET {base_url}/models."""
    base = _normalize_base_url(base_url)
    url = f"{base}/models" if base.endswith("/v1") else f"{base}/v1/models"
    with httpx.Client(timeout=timeout) as client:
        resp = client.get(url, headers=_headers(api_key))
        if resp.status_code == 404 and not base.endswith("/v1"):
            resp = client.get(f"{base}/models", headers=_headers(api_key))
        resp.raise_for_status()
        payload = resp.json()
    data = payload.get("data") if isinstance(payload, dict) else payload
    if not isinstance(data, list):
        return []
    models = [str(m.get("id")).strip() for m in data if isinstance(m, dict) and m.get("id")]
    return sorted(set(models))


def test_connection(base_url: str, api_key: str, model: str, timeout: float = 20.0) -> dict[str, Any]:
    """Verify API reachability and model availability."""
    base = _normalize_base_url(base_url)
    url = f"{base}/chat/completions" if base.endswith("/v1") else f"{base}/v1/chat/completions"
    body = {
        "model": model,
        "messages": [{"role": "user", "content": "Reply with OK"}],
        "max_tokens": 8,
        "temperature": 0,
    }
    with httpx.Client(timeout=timeout) as client:
        resp = client.post(url, headers=_headers(api_key), json=body)
        if resp.status_code == 404 and not base.endswith("/v1"):
            resp = client.post(f"{base}/chat/completions", headers=_headers(api_key), json=body)
        resp.raise_for_status()
        data = resp.json()
    reply = (
        data.get("choices", [{}])[0]
        .get("message", {})
        .get("content", "")
        .strip()
    )
    return {"ok": True, "model": data.get("model") or model, "reply": reply or "OK"}


def _extract_json_block(text: str) -> dict[str, Any]:
    raw = (text or "").strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", raw, re.DOTALL)
    if m:
        raw = m.group(1)
    else:
        start = raw.find("{")
        end = raw.rfind("}")
        if start >= 0 and end > start:
            raw = raw[start : end + 1]
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise ValueError("LLM response JSON must be an object")
    return parsed


def chat_json(
    base_url: str,
    api_key: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    timeout: float = 90.0,
) -> dict[str, Any]:
    """Call OpenAI-compatible chat completions and parse a strict JSON object."""
    base = _normalize_base_url(base_url)
    url = f"{base}/chat/completions" if base.endswith("/v1") else f"{base}/v1/chat/completions"
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.1,
    }
    with httpx.Client(timeout=timeout) as client:
        resp = client.post(url, headers=_headers(api_key), json=body)
        if resp.status_code == 404 and not base.endswith("/v1"):
            resp = client.post(f"{base}/chat/completions", headers=_headers(api_key), json=body)
        resp.raise_for_status()
        data = resp.json()
    content = data["choices"][0]["message"]["content"]
    return _extract_json_block(content)
