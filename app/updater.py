"""Zero-Git GitHub public-repo auto-update engine with strict local data protection."""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path
from typing import Any, Callable

import httpx

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = {
    "repo_owner": "Meacle",
    "repo_name": "report-generator-workbench",
    "branch": "main",
}

# Top-level directories/files that MUST NEVER be overwritten or deleted during update.
PROTECTED_TOP_LEVEL = frozenset({
    "data",
    "reference",
    "venv",
    ".git",
    "update_config.json",
    ".pytest_cache",
    "__pycache__",
})

_PLACEHOLDER_OWNERS = {"", "你的github用户名", "your-username", "owner"}
_PLACEHOLDER_REPOS = {"", "你的仓库名", "your-repo", "repo"}


def parse_semver(version_str: str) -> tuple[int, ...]:
    """Parse semantic version string like 'v2.1.0' or '2.1.0-beta.1' into integer tuple."""
    cleaned = (version_str or "").strip().lstrip("vV")
    if not cleaned:
        return (0, 0, 0)
    core = re.split(r"[-+]", cleaned, maxsplit=1)[0]
    parts: list[int] = []
    for tok in core.split("."):
        m = re.match(r"(\d+)", tok.strip())
        parts.append(int(m.group(1)) if m else 0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def is_newer_version(remote_version: str, local_version: str) -> bool:
    """Return True strictly when remote SemVer > local SemVer."""
    return parse_semver(remote_version) > parse_semver(local_version)


def read_local_version(root_dir: Path = ROOT_DIR) -> str:
    vf = root_dir / "VERSION"
    if vf.exists():
        text = vf.read_text(encoding="utf-8", errors="ignore").strip()
        if text:
            return text.lstrip("vV")
    return "0.0.0"


def read_local_changelog(root_dir: Path = ROOT_DIR) -> str:
    cf = root_dir / "CHANGELOG.md"
    if cf.exists():
        return cf.read_text(encoding="utf-8", errors="ignore").strip()
    return ""


def load_update_config(root_dir: Path = ROOT_DIR) -> dict[str, str]:
    cfg_path = root_dir / "update_config.json"
    cfg = dict(DEFAULT_CONFIG)
    if cfg_path.exists():
        try:
            raw = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for key in ("repo_owner", "repo_name", "branch"):
                    val = str(raw.get(key, "") or "").strip()
                    if val:
                        cfg[key] = val
        except Exception:
            pass
    return cfg


def save_update_config(
    repo_owner: str,
    repo_name: str,
    branch: str = "main",
    root_dir: Path = ROOT_DIR,
) -> dict[str, str]:
    cfg = {
        "repo_owner": (repo_owner or "").strip() or DEFAULT_CONFIG["repo_owner"],
        "repo_name": (repo_name or "").strip() or DEFAULT_CONFIG["repo_name"],
        "branch": (branch or "").strip() or "main",
    }
    cfg_path = root_dir / "update_config.json"
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return cfg


def _is_configured(cfg: dict[str, str]) -> bool:
    return (
        cfg.get("repo_owner", "").strip().lower() not in _PLACEHOLDER_OWNERS
        and cfg.get("repo_name", "").strip().lower() not in _PLACEHOLDER_REPOS
    )


def _sha256_file(path: Path) -> str:
    if not path.exists():
        return ""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_for_updates(root_dir: Path = ROOT_DIR, timeout: float = 8.0) -> dict[str, Any]:
    """Check GitHub public repo for a newer VERSION, latest commit info, and CHANGELOG."""
    current_version = read_local_version(root_dir)
    cfg = load_update_config(root_dir)
    base_res: dict[str, Any] = {
        "ok": False,
        "current_version": current_version,
        "latest_version": current_version,
        "has_update": False,
        "commit_message": "",
        "commit_date": "",
        "commit_sha": "",
        "changelog": read_local_changelog(root_dir),
        "error": "",
        "config": cfg,
    }

    if not _is_configured(cfg):
        base_res["error"] = "尚未配置有效的 GitHub 仓库地址，请在下方填写仓库信息后重试。"
        return base_res

    owner = cfg["repo_owner"]
    repo = cfg["repo_name"]
    branch = cfg["branch"]
    headers = {"User-Agent": f"SGS-Report-Workbench/{current_version}"}

    try:
        with httpx.Client(timeout=timeout, follow_redirects=True, headers=headers) as client:
            ver_url = f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}/VERSION"
            r_ver = client.get(ver_url)
            if r_ver.status_code == 404:
                base_res["error"] = f"远程仓库未找到 VERSION 文件（请确认 {owner}/{repo} 的 {branch} 分支已推送 VERSION）。"
                return base_res
            r_ver.raise_for_status()
            latest_version = r_ver.text.strip().lstrip("vV")
            if not latest_version:
                base_res["error"] = "远程 VERSION 文件为空。"
                return base_res

            base_res["latest_version"] = latest_version
            base_res["has_update"] = is_newer_version(latest_version, current_version)
            base_res["ok"] = True

            # Optional: fetch latest commit info
            try:
                commit_url = f"https://api.github.com/repos/{owner}/{repo}/commits/{branch}"
                r_com = client.get(commit_url)
                if r_com.status_code == 200:
                    cj = r_com.json()
                    commit_obj = cj.get("commit", {}) if isinstance(cj, dict) else {}
                    base_res["commit_message"] = (commit_obj.get("message") or "").strip()
                    base_res["commit_date"] = (
                        (commit_obj.get("committer") or {}).get("date")
                        or (commit_obj.get("author") or {}).get("date")
                        or ""
                    )
                    base_res["commit_sha"] = str(cj.get("sha") or "")[:7]
            except Exception:
                pass

            # Optional: fetch remote CHANGELOG.md
            try:
                cl_url = f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}/CHANGELOG.md"
                r_cl = client.get(cl_url)
                if r_cl.status_code == 200 and r_cl.text.strip():
                    base_res["changelog"] = r_cl.text.strip()
            except Exception:
                pass

            return base_res
    except httpx.TimeoutException:
        base_res["error"] = "连接 GitHub 超时（请检查网络），工作台本地离线功能不受影响。"
        return base_res
    except Exception as exc:
        base_res["error"] = f"无法连接 GitHub 检查更新（{exc.__class__.__name__}），工作台离线功能不受影响。"
        return base_res


def download_repo_zip(cfg: dict[str, str], timeout: float = 90.0) -> bytes:
    """Download GitHub branch archive ZIP into memory."""
    owner = cfg["repo_owner"]
    repo = cfg["repo_name"]
    branch = cfg["branch"]
    url = f"https://github.com/{owner}/{repo}/archive/refs/heads/{branch}.zip"
    headers = {"User-Agent": "SGS-Report-Workbench-Updater"}
    with httpx.Client(timeout=timeout, follow_redirects=True, headers=headers) as client:
        resp = client.get(url)
        resp.raise_for_status()
        return resp.content


def _strip_archive_prefix(members: list[zipfile.ZipInfo]) -> str:
    """Detect common GitHub archive top-level folder prefix (e.g. 'repo-main/')."""
    top_dirs = set()
    for info in members:
        parts = Path(info.filename).parts
        if parts:
            top_dirs.add(parts[0])
    if len(top_dirs) == 1:
        sole = next(iter(top_dirs))
        if all(m.filename == sole or m.filename.startswith(sole + "/") for m in members):
            return sole + "/"
    return ""


def apply_zip_update(
    zip_bytes: bytes,
    root_dir: Path = ROOT_DIR,
    progress_cb: Callable[[int, str], None] | None = None,
) -> dict[str, Any]:
    """Validate ZIP and incrementally overwrite non-protected files without deleting local data."""
    root_resolved = root_dir.resolve()
    req_path = root_resolved / "requirements.txt"
    req_hash_before = _sha256_file(req_path)

    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
    except zipfile.BadZipFile as exc:
        raise ValueError("下载的更新包已损坏，不是有效的 ZIP 文件。") from exc

    with zf:
        bad_member = zf.testzip()
        if bad_member is not None:
            raise ValueError(f"更新包校验失败，损坏文件: {bad_member}")

        members = [m for m in zf.infolist() if not m.is_dir()]
        if not members:
            raise ValueError("更新包为空，未包含可更新文件。")

        prefix = _strip_archive_prefix(zf.infolist())
        updated_files: list[str] = []
        skipped_protected: list[str] = []

        total = len(members)
        for idx, info in enumerate(members, start=1):
            raw_name = info.filename.replace("\\", "/")
            if prefix and raw_name.startswith(prefix):
                rel_str = raw_name[len(prefix):]
            else:
                rel_str = raw_name
            rel_str = rel_str.lstrip("/")
            if not rel_str:
                continue

            rel_path = Path(rel_str)
            # Security: block zip-slip / path traversal
            if rel_path.is_absolute() or ".." in rel_path.parts:
                raise ValueError(f"更新包包含非法路径，已中止更新: {raw_name}")

            top_segment = rel_path.parts[0]
            if top_segment in PROTECTED_TOP_LEVEL:
                skipped_protected.append(rel_str)
                continue

            dest = (root_resolved / rel_path).resolve()
            if not str(dest).startswith(str(root_resolved)):
                raise ValueError(f"更新包路径越界，已中止更新: {raw_name}")

            dest.parent.mkdir(parents=True, exist_ok=True)
            data = zf.read(info)
            dest.write_bytes(data)
            updated_files.append(rel_str)

            if progress_cb and (idx % 10 == 0 or idx == total):
                progress_cb(idx, f"已安全更新 {idx}/{total} 个文件")

    req_hash_after = _sha256_file(req_path)
    return {
        "updated_files": updated_files,
        "skipped_protected": skipped_protected,
        "requirements_changed": bool(req_hash_after and req_hash_after != req_hash_before),
        "new_version": read_local_version(root_resolved),
    }


def sync_dependencies(root_dir: Path = ROOT_DIR, python_exe: str | None = None) -> dict[str, Any]:
    """Install updated Python dependencies via current venv pip."""
    req_file = root_dir / "requirements.txt"
    if not req_file.exists():
        return {"ran": False, "ok": True, "detail": "未找到 requirements.txt，跳过"}

    py = python_exe or sys.executable
    mirrors = [
        [py, "-m", "pip", "install", "--disable-pip-version-check", "-q", "-r", str(req_file), "-i", "https://pypi.tuna.tsinghua.edu.cn/simple"],
        [py, "-m", "pip", "install", "--disable-pip-version-check", "-q", "-r", str(req_file)],
    ]
    last_err = ""
    for cmd in mirrors:
        proc = subprocess.run(cmd, cwd=str(root_dir), capture_output=True, text=True, timeout=240)
        if proc.returncode == 0:
            return {"ran": True, "ok": True, "detail": "依赖同步完成"}
        last_err = (proc.stderr or proc.stdout or "").strip()[-400:]
    raise RuntimeError(f"自动安装依赖失败: {last_err}")


def spawn_windows_restart(
    root_dir: Path = ROOT_DIR,
    port: int = 8002,
    pid: int | None = None,
    python_exe: str | None = None,
) -> Path:
    """Generate and launch a detached Windows batch helper that restarts uvicorn cleanly."""
    target_pid = pid or os.getpid()
    py = python_exe or sys.executable
    bat_path = Path(tempfile.gettempdir()) / f"sgs_workbench_restart_{target_pid}_{int(time.time())}.bat"
    script = (
        "@echo off\r\n"
        "chcp 65001 >nul\r\n"
        "timeout /t 2 /nobreak >nul\r\n"
        f"taskkill /PID {target_pid} /F >nul 2>nul\r\n"
        "timeout /t 1 /nobreak >nul\r\n"
        f'cd /d "{root_dir.resolve()}"\r\n'
        f'start "" /B "{py}" -m uvicorn app.main:app --host 127.0.0.1 --port {port} --timeout-keep-alive 300 --log-level warning\r\n'
        'del "%~f0" >nul 2>nul\r\n'
    )
    bat_path.write_text(script, encoding="utf-8")

    if os.name == "nt":
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200) | getattr(
            subprocess, "DETACHED_PROCESS", 0x00000008
        )
        subprocess.Popen(
            ["cmd.exe", "/c", str(bat_path)],
            cwd=str(root_dir.resolve()),
            creationflags=flags,
            close_fds=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
        )
    return bat_path


class UpdateJobManager:
    """Thread-safe 4-stage update pipeline state for frontend polling."""

    def __init__(self, root_dir: Path = ROOT_DIR, port: int = 8002) -> None:
        self.root_dir = root_dir
        self.port = port
        self._lock = threading.Lock()
        self._state: dict[str, Any] = {
            "running": False,
            "stage": "idle",  # idle | downloading | extracting | installing_deps | restarting | done | error
            "step_index": 0,  # 0..4
            "percent": 0,
            "message": "",
            "error": "",
            "new_version": read_local_version(root_dir),
            "updated_count": 0,
            "requirements_changed": False,
        }

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._state)

    def _set(self, **kwargs: Any) -> None:
        with self._lock:
            self._state.update(kwargs)

    def start(self) -> dict[str, Any]:
        with self._lock:
            if self._state["running"]:
                return dict(self._state)
            self._state.update(
                running=True,
                stage="downloading",
                step_index=1,
                percent=15,
                message="正在从 GitHub 下载最新源码包...",
                error="",
                updated_count=0,
                requirements_changed=False,
            )
        t = threading.Thread(target=self._run_pipeline, daemon=True)
        t.start()
        return self.snapshot()

    def _run_pipeline(self) -> None:
        try:
            cfg = load_update_config(self.root_dir)
            if not _is_configured(cfg):
                raise ValueError("尚未配置有效的 GitHub 仓库地址。")

            # Stage 1: Download & validate ZIP
            zip_bytes = download_repo_zip(cfg)
            self._set(
                stage="extracting",
                step_index=2,
                percent=45,
                message="下载完成，正在校验并安全增量覆盖代码（自动保护本地数据库与自定义标准）...",
            )

            # Stage 2: Protected incremental extraction
            res = apply_zip_update(zip_bytes, self.root_dir)
            self._set(
                updated_count=len(res["updated_files"]),
                requirements_changed=res["requirements_changed"],
                new_version=res["new_version"],
            )

            # Stage 3: Sync dependencies if requirements.txt changed
            self._set(
                stage="installing_deps",
                step_index=3,
                percent=72,
                message=(
                    "检测到依赖清单变动，正在自动安装新增依赖..."
                    if res["requirements_changed"]
                    else "依赖清单无变化，跳过依赖安装..."
                ),
            )
            if res["requirements_changed"]:
                sync_dependencies(self.root_dir)

            # Stage 4: Detached Windows self-restart
            self._set(
                stage="restarting",
                step_index=4,
                percent=95,
                message=f"更新包已部署（v{res['new_version']}），正在无感重启工作台服务...",
            )
            spawn_windows_restart(self.root_dir, port=self.port)
        except Exception as exc:
            self._set(
                running=False,
                stage="error",
                error=str(exc),
                message=f"更新中止：{exc}",
            )
