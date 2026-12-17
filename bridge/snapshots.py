"""纯 Python 内容寻址快照引擎：零外部依赖，去重省空间，支持差异查看与一键回滚。"""
from __future__ import annotations

import difflib
import hashlib
import json
import shutil
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .sandbox import Sandbox, SandboxError


class SnapshotManager:
    def __init__(self, sandbox: Sandbox, snapshots_dir: Path, max_snapshots: int = 80) -> None:
        self.sandbox = sandbox
        self.snapshots_dir = snapshots_dir
        self.objects_dir = snapshots_dir / "objects"
        self.index_path = snapshots_dir / "index.json"
        self.max_snapshots = max_snapshots
        self._lock = threading.RLock()
        self.objects_dir.mkdir(parents=True, exist_ok=True)

    def _load_index(self) -> list[dict[str, Any]]:
        if not self.index_path.exists():
            return []
        try:
            return json.loads(self.index_path.read_text(encoding="utf-8"))
        except Exception:
            return []

    def _save_index(self, items: list[dict[str, Any]]) -> None:
        self.index_path.parent.mkdir(parents=True, exist_ok=True)
        self.index_path.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")

    def _scan_workspace(self) -> dict[str, dict[str, Any]]:
        manifest: dict[str, dict[str, Any]] = {}
        for fp in sorted(self.sandbox.root.rglob("*")):
            if not fp.is_file() or ".git" in fp.parts:
                continue
            try:
                rel = self.sandbox.rel(fp)
                self.sandbox.resolve(rel)
            except SandboxError:
                continue
            data = fp.read_bytes()
            sha = hashlib.sha256(data).hexdigest()
            obj_path = self.objects_dir / sha
            if not obj_path.exists():
                obj_path.write_bytes(data)
            manifest[rel] = {"sha256": sha, "size": len(data)}
        return manifest

    def create_snapshot(self, reason: str = "manual") -> dict[str, Any]:
        with self._lock:
            manifest = self._scan_workspace()
            snap_id = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
            entry = {
                "id": snap_id,
                "ts": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
                "epoch": round(time.time(), 3),
                "reason": reason,
                "file_count": len(manifest),
                "files": manifest,
            }
            index = self._load_index()
            index.append(entry)
            if len(index) > self.max_snapshots:
                index = index[-self.max_snapshots :]
            self._save_index(index)
            return {
                "id": snap_id,
                "ts": entry["ts"],
                "reason": reason,
                "file_count": len(manifest),
            }

    def list_snapshots(self, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock:
            index = self._load_index()
            out = [
                {
                    "id": s["id"],
                    "ts": s["ts"],
                    "reason": s.get("reason", ""),
                    "file_count": s.get("file_count", len(s.get("files", {}))),
                }
                for s in reversed(index[-limit:])
            ]
            return out

    def _find_snapshot(self, snapshot_id: str | None) -> dict[str, Any]:
        index = self._load_index()
        if not index:
            raise ValueError("当前没有任何历史快照。")
        if not snapshot_id or snapshot_id == "latest":
            return index[-1]
        for s in reversed(index):
            if s["id"] == snapshot_id:
                return s
        raise ValueError(f"未找到指定快照: {snapshot_id}")

    def diff(self, snapshot_id: str | None = None, max_chars: int = 12000) -> dict[str, Any]:
        with self._lock:
            snap = self._find_snapshot(snapshot_id)
            old_files: dict[str, dict[str, Any]] = snap.get("files", {})
            cur_files = self._scan_workspace()

            added = sorted(set(cur_files) - set(old_files))
            deleted = sorted(set(old_files) - set(cur_files))
            modified = sorted(
                k for k in (set(cur_files) & set(old_files)) if cur_files[k]["sha256"] != old_files[k]["sha256"]
            )

            patches: list[str] = []
            chars = 0
            for rel in modified:
                old_obj = self.objects_dir / old_files[rel]["sha256"]
                cur_obj = self.objects_dir / cur_files[rel]["sha256"]
                try:
                    old_lines = old_obj.read_text(encoding="utf-8").splitlines()
                    cur_lines = cur_obj.read_text(encoding="utf-8").splitlines()
                    udiff = "\n".join(
                        difflib.unified_diff(old_lines, cur_lines, fromfile=f"a/{rel}", tofile=f"b/{rel}", lineterm="")
                    )
                except Exception:
                    udiff = f"[二进制文件已变更] {rel}"
                if chars + len(udiff) > max_chars and patches:
                    patches.append("...(差异过长已截断)")
                    break
                patches.append(udiff)
                chars += len(udiff)

            return {
                "snapshot_id": snap["id"],
                "snapshot_ts": snap["ts"],
                "added": added,
                "modified": modified,
                "deleted": deleted,
                "diff": "\n\n".join(patches),
            }

    def rollback(self, snapshot_id: str | None = None) -> dict[str, Any]:
        with self._lock:
            target_snap = self._find_snapshot(snapshot_id)
            # 回滚前先保存当前状态，防止误点回滚丢失内容
            safety = self.create_snapshot(reason=f"回滚前自动备份 (目标: {target_snap['id']})")

            target_files: dict[str, dict[str, Any]] = target_snap.get("files", {})

            # 删除当前不在目标快照中的文件
            for fp in sorted(self.sandbox.root.rglob("*"), reverse=True):
                if ".git" in fp.parts:
                    continue
                if fp.is_file():
                    try:
                        rel = self.sandbox.rel(fp)
                    except SandboxError:
                        continue
                    if rel not in target_files:
                        fp.unlink(missing_ok=True)
                elif fp.is_dir() and fp != self.sandbox.root:
                    try:
                        if not any(fp.iterdir()):
                            fp.rmdir()
                    except OSError:
                        pass

            # 恢复目标快照中的文件
            restored = 0
            for rel, meta in target_files.items():
                dst = self.sandbox.resolve(rel, allow_missing=True)
                src = self.objects_dir / meta["sha256"]
                if not src.exists():
                    raise FileNotFoundError(f"快照对象缺失: {rel}")
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                restored += 1

            return {
                "restored_snapshot": target_snap["id"],
                "restored_files": restored,
                "safety_backup_snapshot": safety["id"],
            }
