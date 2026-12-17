"""JSONL 审计日志，存放在沙箱目录之外。"""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class AuditLogger:
    def __init__(self, log_path: Path) -> None:
        self._path = log_path
        self._lock = threading.Lock()
        self._path.parent.mkdir(parents=True, exist_ok=True)

    def log(
        self,
        tool: str,
        args_summary: dict[str, Any] | None = None,
        ok: bool = True,
        detail: str = "",
        actor: str = "gemini",
    ) -> None:
        entry = {
            "ts": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
            "epoch": round(time.time(), 3),
            "actor": actor,
            "tool": tool,
            "ok": ok,
            "args": _truncate_dict(args_summary or {}),
            "detail": (detail or "")[:400],
        }
        line = json.dumps(entry, ensure_ascii=False)
        with self._lock:
            with self._path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")

    def tail(self, limit: int = 80) -> list[dict[str, Any]]:
        if not self._path.exists():
            return []
        with self._lock:
            lines = self._path.read_text(encoding="utf-8", errors="replace").splitlines()
        out: list[dict[str, Any]] = []
        for raw in lines[-limit:]:
            try:
                out.append(json.loads(raw))
            except Exception:
                continue
        return list(reversed(out))


def _truncate_dict(data: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in data.items():
        s = str(v)
        out[k] = s if len(s) <= 200 else s[:200] + "...(truncated)"
    return out
