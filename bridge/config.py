"""配置管理与 Windows DPAPI 加密辅助。"""
from __future__ import annotations

import base64
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_WORKSPACE = PROJECT_ROOT.parent / "gemini-workspace"
DEFAULT_DATA_DIR = PROJECT_ROOT / ".bridge_data"


@dataclass
class BridgeConfig:
    workspace_dir: Path = field(default_factory=lambda: Path(os.environ.get("BRIDGE_WORKSPACE", str(DEFAULT_WORKSPACE))))
    data_dir: Path = field(default_factory=lambda: Path(os.environ.get("BRIDGE_DATA_DIR", str(DEFAULT_DATA_DIR))))
    mcp_host: str = "127.0.0.1"
    mcp_port: int = 8765
    panel_host: str = "127.0.0.1"
    panel_port: int = 8766
    public_url: str = ""  # 例如 https://your-host.tailnet.ts.net

    # 省额度与体量限制
    max_read_chars: int = 16000
    max_search_matches: int = 80
    max_file_bytes: int = 20 * 1024 * 1024  # 20MB
    max_image_edge: int = 1280
    max_image_bytes: int = 1024 * 1024  # 1MB
    exec_timeout_sec: int = 60
    max_exec_output_chars: int = 12000

    def ensure_dirs(self) -> None:
        self.workspace_dir.mkdir(parents=True, exist_ok=True)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        (self.data_dir / "snapshots").mkdir(parents=True, exist_ok=True)

    @property
    def settings_path(self) -> Path:
        return self.data_dir / "settings.json"

    @property
    def state_path(self) -> Path:
        return self.data_dir / "state.json"

    @property
    def audit_path(self) -> Path:
        return self.data_dir / "audit.jsonl"

    @property
    def auth_store_path(self) -> Path:
        return self.data_dir / "auth_store.dat"

    @property
    def sync_map_path(self) -> Path:
        return self.data_dir / "sync_map.json"

    def save_settings(self) -> None:
        self.ensure_dirs()
        payload = {
            "workspace_dir": str(self.workspace_dir),
            "public_url": self.public_url,
            "mcp_port": self.mcp_port,
            "panel_port": self.panel_port,
        }
        self.settings_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    @classmethod
    def load(cls, workspace_dir: Path | None = None, data_dir: Path | None = None) -> "BridgeConfig":
        cfg = cls()
        if workspace_dir is not None:
            cfg.workspace_dir = Path(workspace_dir)
        if data_dir is not None:
            cfg.data_dir = Path(data_dir)
        cfg.ensure_dirs()
        if cfg.settings_path.exists():
            try:
                saved = json.loads(cfg.settings_path.read_text(encoding="utf-8"))
                if workspace_dir is None and saved.get("workspace_dir"):
                    cfg.workspace_dir = Path(saved["workspace_dir"])
                if saved.get("public_url"):
                    cfg.public_url = str(saved["public_url"]).rstrip("/")
                if saved.get("mcp_port"):
                    cfg.mcp_port = int(saved["mcp_port"])
                if saved.get("panel_port"):
                    cfg.panel_port = int(saved["panel_port"])
            except Exception:
                pass
        cfg.ensure_dirs()
        return cfg


def protect_bytes(raw: bytes) -> bytes:
    """优先使用 Windows DPAPI 加密当前用户机密数据。"""
    try:
        import win32crypt  # type: ignore

        encrypted = win32crypt.CryptProtectData(raw, "GeminiAgentBridge", None, None, None, 0)
        return b"DPAPI:" + base64.b64encode(encrypted)
    except Exception:
        return b"PLAIN:" + base64.b64encode(raw)


def unprotect_bytes(blob: bytes) -> bytes:
    if blob.startswith(b"DPAPI:"):
        import win32crypt  # type: ignore

        raw = base64.b64decode(blob[6:])
        _, decrypted = win32crypt.CryptUnprotectData(raw, None, None, None, 0)
        return decrypted
    if blob.startswith(b"PLAIN:"):
        return base64.b64decode(blob[6:])
    return blob


def write_encrypted_json(path: Path, data: dict[str, Any]) -> None:
    raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(protect_bytes(raw))


def read_encrypted_json(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        raw = unprotect_bytes(path.read_bytes())
        return json.loads(raw.decode("utf-8"))
    except Exception:
        return None
