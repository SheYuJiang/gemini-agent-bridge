"""可选多文件项目同步：把真实项目复制进沙箱，改完后先预览差异并确认再拷回原位置。"""
from __future__ import annotations

import difflib
import json
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from .sandbox import Sandbox


class SyncManager:
    def __init__(self, sandbox: Sandbox, map_path: Path) -> None:
        self.sandbox = sandbox
        self.map_path = map_path

    def _load_map(self) -> dict[str, str]:
        if not self.map_path.exists():
            return {}
        try:
            return json.loads(self.map_path.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _save_map(self, mapping: dict[str, str]) -> None:
        self.map_path.parent.mkdir(parents=True, exist_ok=True)
        self.map_path.write_text(json.dumps(mapping, ensure_ascii=False, indent=2), encoding="utf-8")

    def list_mappings(self) -> dict[str, str]:
        return self._load_map()

    def sync_in(self, source_paths: list[str]) -> dict[str, Any]:
        mapping = self._load_map()
        copied: list[dict[str, str]] = []
        for raw in source_paths:
            src = Path(raw).expanduser().resolve()
            if not src.exists():
                raise FileNotFoundError(f"源路径不存在: {raw}")
            if src.is_file():
                rel = src.name
                dst = self.sandbox.resolve(rel, allow_missing=True)
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                mapping[rel] = str(src)
                copied.append({"workspace": rel, "origin": str(src)})
            else:
                base_name = src.name
                for fp in sorted(src.rglob("*")):
                    if not fp.is_file() or ".git" in fp.parts:
                        continue
                    sub = fp.relative_to(src).as_posix()
                    rel = f"{base_name}/{sub}"
                    dst = self.sandbox.resolve(rel, allow_missing=True)
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(fp, dst)
                    mapping[rel] = str(fp)
                    copied.append({"workspace": rel, "origin": str(fp)})
        self._save_map(mapping)
        return {"copied_count": len(copied), "files": copied[:50]}

    def preview_sync_out(self) -> dict[str, Any]:
        mapping = self._load_map()
        changes: list[dict[str, Any]] = []
        for rel, origin_str in sorted(mapping.items()):
            ws_file = self.sandbox.root / rel
            orig_file = Path(origin_str)
            if not ws_file.exists():
                changes.append({"workspace": rel, "origin": origin_str, "status": "deleted_in_workspace", "diff": ""})
                continue
            if not orig_file.exists():
                changes.append({"workspace": rel, "origin": origin_str, "status": "new_at_origin", "diff": ""})
                continue
            ws_bytes = ws_file.read_bytes()
            orig_bytes = orig_file.read_bytes()
            if ws_bytes == orig_bytes:
                continue
            try:
                udiff = "\n".join(
                    difflib.unified_diff(
                        orig_bytes.decode("utf-8").splitlines(),
                        ws_bytes.decode("utf-8").splitlines(),
                        fromfile=f"原文件/{rel}",
                        tofile=f"工作区/{rel}",
                        lineterm="",
                    )
                )
            except Exception:
                udiff = "[二进制文件有变更]"
            changes.append({"workspace": rel, "origin": origin_str, "status": "modified", "diff": udiff[:4000]})
        return {"tracked_files": len(mapping), "changed_count": len(changes), "changes": changes}

    def apply_sync_out(self, confirm: bool = False) -> dict[str, Any]:
        if not confirm:
            raise ValueError("同步回原文件需要明确确认（confirm=True）。")
        preview = self.preview_sync_out()
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        applied: list[dict[str, str]] = []
        for item in preview["changes"]:
            if item["status"] == "deleted_in_workspace":
                continue
            ws_file = self.sandbox.root / item["workspace"]
            orig_file = Path(item["origin"])
            backup_path = ""
            if orig_file.exists():
                bak = orig_file.with_name(f"{orig_file.name}.bridge_bak_{stamp}")
                shutil.copy2(orig_file, bak)
                backup_path = str(bak)
            orig_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ws_file, orig_file)
            applied.append({"origin": str(orig_file), "backup": backup_path})
        return {"applied_count": len(applied), "applied": applied}
