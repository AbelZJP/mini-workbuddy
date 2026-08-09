from __future__ import annotations

import json
import mimetypes
import shutil
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class DeliveryError(ValueError):
    pass


OFFICE_SUFFIXES = {".ppt", ".pptx", ".doc", ".docx", ".xls", ".xlsx"}

def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _preview_kind(path: Path, content_type: str) -> str:
    suffix = path.suffix.lower()
    if content_type.startswith("image/"):
        return "image"
    if content_type.startswith("video/"):
        return "video"
    if content_type.startswith("audio/"):
        return "audio"
    if suffix == ".pdf" or content_type == "application/pdf":
        return "pdf"
    if suffix in OFFICE_SUFFIXES:
        return "office"
    return "file"


def _delivery_item(row: dict[str, Any]) -> dict[str, Any]:
    try:
        preview_paths = json.loads(row.get("preview_paths") or "[]")
    except json.JSONDecodeError:
        preview_paths = []
    return {
        "id": row["id"],
        "path": row["path"],
        "name": row["name"],
        "description": row.get("description") or "",
        "artifact_type": row.get("artifact_type") or "file",
        "content_type": row.get("content_type") or "application/octet-stream",
        "size": int(row.get("size") or 0),
        "position": int(row["position"]),
        "is_primary": int(row["position"]) == 0,
        "preview_kind": row.get("preview_kind") or "file",
        "preview_path": row.get("preview_path") or "",
        "preview_paths": preview_paths if isinstance(preview_paths, list) else [],
        "preview_error": row.get("preview_error") or "",
    }


def _public_delivery(store: Any, row: dict[str, Any]) -> dict[str, Any]:
    items = store.all("delivery_items", "delivery_id=? ORDER BY position", (row["id"],))
    return {
        "id": row["id"],
        "task_id": row["task_id"],
        "run_id": row["run_id"],
        "summary": row.get("summary") or "",
        "source": row.get("source") or "agent",
        "created_at": row["created_at"],
        "items": [_delivery_item(item) for item in items],
    }


def latest_delivery(store: Any, task_id: str) -> dict[str, Any] | None:
    row = store.one("deliveries", "task_id=? ORDER BY created_at DESC", (task_id,))
    return _public_delivery(store, row) if row else None


def _validated_item(workspace_root: Path, value: dict[str, Any]) -> tuple[Path, dict[str, Any]]:
    raw_path = str(value.get("path") or "").replace("\\", "/").strip()
    source = Path(raw_path)
    if not raw_path or source.is_absolute():
        raise DeliveryError("交付文件必须是当前工作空间内的相对路径")
    target = (workspace_root / source).resolve()
    if not target.is_relative_to(workspace_root) or not target.is_file():
        raise DeliveryError(f"交付文件不存在或超出当前工作空间：{raw_path}")
    relative = target.relative_to(workspace_root).as_posix()
    content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
    name = str(value.get("name") or target.name).strip() or target.name
    return target, {
        "path": relative,
        "name": name[:160],
        "description": str(value.get("description") or "").strip()[:500],
        "artifact_type": target.suffix.lower().lstrip(".") or "file",
        "content_type": content_type,
        "size": target.stat().st_size,
        "preview_kind": _preview_kind(target, content_type),
    }


def present_files(
    store: Any,
    task_id: str,
    run_id: str,
    workspace_root: str,
    files: list[dict[str, Any]],
    summary: str = "",
    source: str = "agent",
) -> dict[str, Any]:
    if store.one("deliveries", "run_id=?", (run_id,)):
        raise DeliveryError("本次任务已完成交付，不能重复调用 present_files")
    if not files:
        raise DeliveryError("至少需要交付一个成果文件")
    if len(files) > 20:
        raise DeliveryError("单次最多交付 20 个成果文件")
    root = Path(workspace_root).expanduser().resolve()
    if not root.is_dir():
        raise DeliveryError("当前工作空间不存在")
    prepared = [_validated_item(root, value) for value in files]
    paths = [item[1]["path"] for item in prepared]
    if len(paths) != len(set(paths)):
        raise DeliveryError("交付文件不能重复")
    stamp = _now()
    delivery_id = uuid.uuid4().hex
    delivery_row = {
        "id": delivery_id,
        "task_id": task_id,
        "run_id": run_id,
        "summary": str(summary or "").strip()[:1000],
        "source": source,
        "created_at": stamp,
    }
    store.insert("deliveries", delivery_row)
    for position, (_target, item) in enumerate(prepared):
        item_row = {
            "id": uuid.uuid4().hex,
            "delivery_id": delivery_id,
            "position": position,
            **item,
            "preview_path": "",
            "preview_paths": "[]",
            "preview_error": "",
            "created_at": stamp,
        }
        store.insert("delivery_items", item_row)
        if not store.one("artifacts", "task_id=? AND path=?", (task_id, item["path"])):
            store.insert(
                "artifacts",
                {
                    "id": uuid.uuid4().hex,
                    "task_id": task_id,
                    "path": item["path"],
                    "artifact_type": item["artifact_type"],
                    "operation": "created",
                    "previewable": int(item["preview_kind"] in {"image", "pdf"}),
                    "created_at": stamp,
                },
            )
    return prepare_delivery_previews(store, delivery_id, str(root))


def ensure_run_delivery(
    store: Any,
    task_id: str,
    run_id: str,
    workspace_root: str,
    tool_logs: list[dict[str, Any]],
) -> dict[str, Any] | None:
    existing = store.one("deliveries", "run_id=?", (run_id,))
    if existing:
        return _public_delivery(store, existing)
    root = Path(workspace_root).expanduser().resolve()
    candidates: list[dict[str, str]] = []
    seen: set[str] = set()
    for log in tool_logs:
        raw_path = str(log.get("artifact_path") or "").replace("\\", "/").strip()
        source = Path(raw_path)
        if not raw_path or source.is_absolute():
            continue
        target = (root / source).resolve()
        if not target.is_relative_to(root) or not target.is_file():
            continue
        relative = target.relative_to(root).as_posix()
        if relative in seen:
            continue
        seen.add(relative)
        candidates.append({"path": relative, "name": target.name})
    if not candidates:
        return None
    return present_files(
        store,
        task_id=task_id,
        run_id=run_id,
        workspace_root=str(root),
        files=[candidates[-1], *candidates[:-1]],
        summary="系统已自动汇总本次任务生成的成果文件。",
        source="fallback",
    )


def _append_known_file(
    workspace_root: Path,
    raw_path: Any,
    candidates: list[dict[str, str]],
    seen: set[str],
) -> None:
    raw = str(raw_path or "").replace("\\", "/").strip()
    source = Path(raw)
    if not raw or source.is_absolute():
        return
    target = (workspace_root / source).resolve()
    if not target.is_relative_to(workspace_root) or not target.is_file():
        return
    relative = target.relative_to(workspace_root).as_posix()
    if relative not in seen:
        seen.add(relative)
        candidates.append({"path": relative, "name": target.name})


def _artifact_path_from_log(log: dict[str, Any]) -> str:
    path = str(log.get("artifact_path") or "")
    if path:
        return path
    try:
        output = json.loads(str(log.get("output") or ""))
    except json.JSONDecodeError:
        output = {}
    return str(output.get("artifact_path") or "") if isinstance(output, dict) else ""


def _history_run(store: Any, task_id: str) -> str | None:
    existing = store.one("agent_runs", "task_id=? ORDER BY created_at DESC", (task_id,))
    if existing:
        return str(existing["id"])
    task = store.one("tasks", "id=?", (task_id,))
    if not task:
        return None
    stamp = _now()
    run_id = f"history-{uuid.uuid4().hex}"
    store.insert(
        "agent_runs",
        {
            "id": run_id,
            "task_id": task_id,
            "status": "completed",
            "current_step": "已恢复历史交付",
            "model_id": task.get("model_id") or "",
            "permission_mode": task.get("permission_mode") or "readonly",
            "spec": json.dumps({"source": "delivery_history_recovery"}),
            "error": "",
            "cancel_requested": 0,
            "started_at": stamp,
            "finished_at": stamp,
            "last_heartbeat": stamp,
            "created_at": stamp,
            "updated_at": stamp,
        },
    )
    return run_id


def restore_historic_task_delivery(
    store: Any, task_id: str, workspace_root: str
) -> dict[str, Any] | None:
    """Build one delivery for a legacy task from files its old records explicitly named."""
    existing = latest_delivery(store, task_id)
    if existing:
        return existing
    root = Path(workspace_root).expanduser().resolve()
    if not root.is_dir():
        return None
    candidates: list[dict[str, str]] = []
    seen: set[str] = set()
    for artifact in store.all("artifacts", "task_id=? ORDER BY created_at, id", (task_id,)):
        _append_known_file(root, artifact.get("path"), candidates, seen)
    for message in store.messages(task_id, include_compressed=True):
        try:
            metadata = json.loads(message.get("metadata") or "{}")
        except json.JSONDecodeError:
            metadata = {}
        for log in metadata.get("tool_logs", []) if isinstance(metadata, dict) else []:
            if isinstance(log, dict):
                _append_known_file(root, _artifact_path_from_log(log), candidates, seen)
    for run in store.all("agent_runs", "task_id=? ORDER BY created_at", (task_id,)):
        events = store.all(
            "run_events",
            "run_id=? AND event_type='tool.completed' ORDER BY sequence",
            (str(run["id"]),),
        )
        for event in events:
            try:
                payload = json.loads(event.get("payload") or "{}")
            except json.JSONDecodeError:
                payload = {}
            log = payload.get("log") if isinstance(payload, dict) else None
            if isinstance(log, dict):
                _append_known_file(root, _artifact_path_from_log(log), candidates, seen)
    if not candidates:
        return None
    run_id = _history_run(store, task_id)
    if not run_id:
        return None
    return present_files(
        store,
        task_id=task_id,
        run_id=run_id,
        workspace_root=str(root),
        files=[candidates[-1], *candidates[:-1]],
        summary="系统已根据历史任务记录恢复本次成果文件。",
        source="history",
    )


def _preview_output_root(workspace_root: Path, delivery_id: str, item_id: str) -> Path:
    target = workspace_root / ".mini-workbuddy" / "delivery-previews" / delivery_id / item_id
    target.mkdir(parents=True, exist_ok=True)
    return target


def _relative(workspace_root: Path, target: Path) -> str:
    return target.resolve().relative_to(workspace_root).as_posix()


def _office_preview(workspace_root: Path, delivery_id: str, row: dict[str, Any]) -> tuple[str, list[str], str]:
    source = (workspace_root / str(row["path"])).resolve()
    output_root = _preview_output_root(workspace_root, delivery_id, str(row["id"]))
    office = shutil.which("soffice") or shutil.which("libreoffice")
    if not office:
        return "", [], "未检测到 LibreOffice，无法生成 Office 文件预览。"
    try:
        profile_root = output_root / "libreoffice-profile"
        profile_root.mkdir(parents=True, exist_ok=True)
        completed = subprocess.run(
            [
                office,
                "--headless",
                f"-env:UserInstallation={profile_root.resolve().as_uri()}",
                "--convert-to",
                "pdf",
                "--outdir",
                str(output_root),
                str(source),
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return "", [], f"Office 预览转换失败：{exc}"
    pdf = output_root / f"{source.stem}.pdf"
    if completed.returncode != 0 or not pdf.is_file():
        detail = (completed.stderr or completed.stdout or "转换程序未生成 PDF").strip()
        return "", [], f"Office 预览转换失败：{detail[:300]}"
    preview_paths: list[str] = []
    pdftoppm = shutil.which("pdftoppm")
    if pdftoppm:
        try:
            rendered = subprocess.run(
                [pdftoppm, "-jpeg", "-r", "120", str(pdf), str(output_root / "page")],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            if rendered.returncode == 0:
                preview_paths = [
                    _relative(workspace_root, path)
                    for path in sorted(output_root.glob("page-*.jpg"))
                    if path.is_file()
                ]
        except (OSError, subprocess.TimeoutExpired):
            preview_paths = []
    return _relative(workspace_root, pdf), preview_paths, ""


def prepare_delivery_previews(store: Any, delivery_id: str, workspace_root: str) -> dict[str, Any]:
    delivery = store.one("deliveries", "id=?", (delivery_id,))
    if not delivery:
        raise DeliveryError("交付单不存在")
    root = Path(workspace_root).expanduser().resolve()
    if not root.is_dir():
        raise DeliveryError("当前工作空间不存在")
    for item in store.all("delivery_items", "delivery_id=? ORDER BY position", (delivery_id,)):
        if str(item.get("preview_kind")) != "office":
            continue
        preview_path, preview_paths, preview_error = _office_preview(root, delivery_id, item)
        store.update(
            "delivery_items",
            "id",
            item["id"],
            {
                "preview_path": preview_path,
                "preview_paths": json.dumps(preview_paths),
                "preview_error": preview_error,
            },
        )
    return _public_delivery(store, delivery)
