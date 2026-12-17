"""运行权限状态机：默认只读、倒计时允许修改、独立 Shell 开关、紧急断网标记。"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any


class BridgeState:
    def __init__(self, state_path: Path) -> None:
        self._path = state_path
        self._lock = threading.RLock()
        self._write_until: float = 0.0
        self._shell_enabled: bool = False
        self._killed: bool = False
        self._load()

    def _load(self) -> None:
        if not self._path.exists():
            return
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            self._write_until = float(data.get("write_until", 0.0))
            self._shell_enabled = bool(data.get("shell_enabled", False))
            self._killed = bool(data.get("killed", False))
        except Exception:
            pass

    def _save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "write_until": self._write_until,
            "shell_enabled": self._shell_enabled,
            "killed": self._killed,
        }
        self._path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def arm(self, minutes: int = 30) -> dict[str, Any]:
        minutes = max(1, min(int(minutes), 240))
        with self._lock:
            self._killed = False
            self._write_until = time.time() + minutes * 60
            self._save()
            return self.snapshot()

    def disarm(self) -> dict[str, Any]:
        with self._lock:
            self._write_until = 0.0
            self._shell_enabled = False
            self._save()
            return self.snapshot()

    def set_shell_enabled(self, enabled: bool) -> dict[str, Any]:
        with self._lock:
            self._shell_enabled = bool(enabled)
            self._save()
            return self.snapshot()

    def kill(self) -> dict[str, Any]:
        with self._lock:
            self._killed = True
            self._write_until = 0.0
            self._shell_enabled = False
            self._save()
            return self.snapshot()

    def resume(self) -> dict[str, Any]:
        with self._lock:
            self._killed = False
            self._save()
            return self.snapshot()

    @property
    def is_killed(self) -> bool:
        with self._lock:
            return self._killed

    @property
    def is_write_armed(self) -> bool:
        with self._lock:
            if self._killed:
                return False
            if self._write_until > time.time():
                return True
            if self._write_until > 0:
                self._write_until = 0.0
                self._shell_enabled = False
                self._save()
            return False

    @property
    def is_shell_allowed(self) -> bool:
        with self._lock:
            return self.is_write_armed and self._shell_enabled

    def require_not_killed(self) -> None:
        if self.is_killed:
            raise PermissionError("服务已处于紧急断开状态，请在本机控制面板重新开启。")

    def require_write(self) -> None:
        self.require_not_killed()
        if not self.is_write_armed:
            raise PermissionError(
                "当前为只读模式，写入/修改/执行操作已拒绝。请在本机控制面板点击“允许修改（倒计时）”后再试。"
            )

    def require_shell(self) -> None:
        self.require_write()
        if not self.is_shell_allowed:
            raise PermissionError(
                "Shell 命令行执行默认关闭（当前仅允许运行 Python）。如需运行 Shell，请在本机控制面板单独勾选“允许 Shell”。"
            )

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            now = time.time()
            remaining = max(0, int(self._write_until - now)) if not self._killed else 0
            armed = remaining > 0
            if not armed and self._write_until > 0:
                self._write_until = 0.0
                self._shell_enabled = False
                self._save()
            return {
                "killed": self._killed,
                "mode": "killed" if self._killed else ("write" if armed else "read_only"),
                "write_armed": armed,
                "remaining_seconds": remaining,
                "shell_enabled": armed and self._shell_enabled,
            }
