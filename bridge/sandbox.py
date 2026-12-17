"""沙箱路径防护：防止路径穿越、符号链接/联接点逃逸、跨盘符与 UNC 路径。"""
from __future__ import annotations

import os
import re
from pathlib import Path, PureWindowsPath


class SandboxError(PermissionError):
    """非法或越界沙箱访问。"""


_DRIVE_RE = re.compile(r"^[A-Za-z]:")


class Sandbox:
    def __init__(self, root: Path, max_file_bytes: int = 20 * 1024 * 1024) -> None:
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.max_file_bytes = max_file_bytes

    def resolve(self, rel_path: str = ".", *, allow_missing: bool = False) -> Path:
        raw = (rel_path or ".").strip()
        if "\x00" in raw:
            raise SandboxError("路径包含非法空字节。")
        if raw.startswith("\\\\") or raw.startswith("//"):
            raise SandboxError("禁止访问 UNC 网络路径。")
        if _DRIVE_RE.match(raw) or raw.startswith("\\") or raw.startswith("/"):
            raise SandboxError("禁止使用绝对路径或盘符路径，请使用工作区内的相对路径。")

        parts = PureWindowsPath(raw.replace("/", "\\")).parts
        if any(p == ".." for p in parts):
            raise SandboxError("禁止使用 '..' 跳出工作区目录。")

        candidate = self.root.joinpath(*parts) if parts else self.root

        # 逐级检查已存在的路径组件，禁止符号链接或目录联接点(reparse point)逃逸
        cur = self.root
        for part in parts:
            cur = cur / part
            if cur.exists() or cur.is_symlink():
                if _is_link_or_junction(cur):
                    raise SandboxError(f"禁止通过符号链接或联接点访问: {part}")

        resolved = candidate.resolve(strict=False)
        try:
            resolved.relative_to(self.root)
        except ValueError as exc:
            raise SandboxError("解析后的路径超出沙箱工作区范围。") from exc

        if not allow_missing and not resolved.exists():
            raise FileNotFoundError(f"文件或目录不存在: {rel_path}")
        return resolved

    def rel(self, path: Path) -> str:
        resolved = path.resolve(strict=False)
        rel = resolved.relative_to(self.root)
        s = rel.as_posix()
        return "." if s == "" else s

    def check_file_size(self, path: Path) -> int:
        size = path.stat().st_size
        if size > self.max_file_bytes:
            raise ValueError(
                f"文件体积 ({size} 字节) 超过单文件上限 ({self.max_file_bytes} 字节)。"
            )
        return size


def _is_link_or_junction(path: Path) -> bool:
    if path.is_symlink():
        return True
    try:
        st = os.lstat(path)
        # Windows FILE_ATTRIBUTE_REPARSE_POINT = 0x0400
        attrs = getattr(st, "st_file_attributes", 0)
        if attrs & 0x0400:
            return True
    except OSError:
        return False
    return False
