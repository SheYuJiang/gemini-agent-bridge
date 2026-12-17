"""沙箱内文件系统工具：只读浏览/分页读取/搜索 + 校验写入/补丁/移动/删除。"""
from __future__ import annotations

import json
import os
import py_compile
import re
import shutil
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

from .sandbox import Sandbox, SandboxError

TEXT_ENCODINGS = ("utf-8", "utf-8-sig", "gb18030", "utf-16", "latin-1")


def detect_read_text(path: Path) -> tuple[str, str]:
    raw = path.read_bytes()
    if b"\x00" in raw[:4096]:
        raise ValueError("该文件看起来是二进制文件，请使用 extract_document 或 read_image 工具。")
    for enc in TEXT_ENCODINGS:
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8(replace)"


def _quick_meta(path: Path) -> dict[str, Any]:
    st = path.stat()
    info: dict[str, Any] = {
        "name": path.name,
        "type": "dir" if path.is_dir() else "file",
        "size": 0 if path.is_dir() else st.st_size,
        "modified": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
    }
    if path.is_file() and st.st_size <= 2 * 1024 * 1024:
        ext = path.suffix.lower()
        if ext in {".txt", ".md", ".py", ".js", ".ts", ".json", ".yaml", ".yml", ".csv", ".html", ".css", ".log", ".ini", ".toml", ".xml", ".sql"}:
            try:
                text, _ = detect_read_text(path)
                info["lines"] = text.count("\n") + (1 if text else 0)
            except Exception:
                pass
        elif ext == ".pdf":
            try:
                from pypdf import PdfReader

                info["pages"] = len(PdfReader(str(path)).pages)
            except Exception:
                pass
    return info


def list_dir(sandbox: Sandbox, rel_path: str = ".") -> dict[str, Any]:
    target = sandbox.resolve(rel_path)
    if not target.is_dir():
        raise NotADirectoryError(f"不是目录: {rel_path}")
    items = []
    for child in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
        if child.name == ".git":
            continue
        try:
            sandbox.resolve(sandbox.rel(child))
        except SandboxError:
            continue
        items.append(_quick_meta(child))
    return {"path": sandbox.rel(target), "count": len(items), "items": items}


def tree(sandbox: Sandbox, rel_path: str = ".", max_depth: int = 3, max_entries: int = 200) -> dict[str, Any]:
    target = sandbox.resolve(rel_path)
    if not target.is_dir():
        raise NotADirectoryError(f"不是目录: {rel_path}")
    max_depth = max(1, min(int(max_depth), 6))
    lines: list[str] = []
    truncated = False

    def walk(cur: Path, depth: int, prefix: str) -> None:
        nonlocal truncated
        if depth > max_depth or truncated:
            return
        children = sorted(cur.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        children = [c for c in children if c.name != ".git"]
        for idx, child in enumerate(children):
            if len(lines) >= max_entries:
                truncated = True
                return
            try:
                sandbox.resolve(sandbox.rel(child))
            except SandboxError:
                continue
            connector = "└── " if idx == len(children) - 1 else "├── "
            suffix = "/" if child.is_dir() else f" ({child.stat().st_size} B)"
            lines.append(f"{prefix}{connector}{child.name}{suffix}")
            if child.is_dir() and depth < max_depth:
                ext_prefix = "    " if idx == len(children) - 1 else "│   "
                walk(child, depth + 1, prefix + ext_prefix)

    lines.append(f"{sandbox.rel(target)}/")
    walk(target, 1, "")
    return {"path": sandbox.rel(target), "tree": "\n".join(lines), "truncated": truncated}


def read_file(
    sandbox: Sandbox,
    rel_path: str,
    start_line: int = 1,
    end_line: int | None = None,
    max_chars: int = 16000,
) -> dict[str, Any]:
    target = sandbox.resolve(rel_path)
    if not target.is_file():
        raise IsADirectoryError(f"不是文件: {rel_path}")
    sandbox.check_file_size(target)
    text, encoding = detect_read_text(target)
    all_lines = text.splitlines()
    total_lines = len(all_lines)
    start = max(1, int(start_line))
    end = total_lines if end_line is None else min(total_lines, max(start, int(end_line)))

    selected = all_lines[start - 1 : end]
    out_lines: list[str] = []
    char_count = 0
    truncated = False
    actual_end = start - 1

    for offset, line in enumerate(selected):
        line_no = start + offset
        formatted = f"{line_no}: {line}"
        if char_count + len(formatted) + 1 > max_chars and out_lines:
            truncated = True
            break
        out_lines.append(formatted)
        char_count += len(formatted) + 1
        actual_end = line_no

    return {
        "path": sandbox.rel(target),
        "encoding": encoding,
        "total_lines": total_lines,
        "start_line": start,
        "end_line": actual_end,
        "truncated": truncated or actual_end < total_lines,
        "content": "\n".join(out_lines),
        "hint": (
            f"仅返回到第 {actual_end} 行（共 {total_lines} 行）。如需继续，请传入 start_line={actual_end + 1}。"
            if (truncated or actual_end < total_lines)
            else "已读取到文件末尾。"
        ),
    }


def search_files(
    sandbox: Sandbox,
    query: str,
    rel_path: str = ".",
    is_regex: bool = False,
    case_sensitive: bool = False,
    max_matches: int = 80,
) -> dict[str, Any]:
    if not query:
        raise ValueError("搜索关键词不能为空。")
    root = sandbox.resolve(rel_path)
    flags = 0 if case_sensitive else re.IGNORECASE
    pattern = re.compile(query if is_regex else re.escape(query), flags)

    matches: list[dict[str, Any]] = []
    truncated = False

    files_to_scan = [root] if root.is_file() else sorted(root.rglob("*"))
    for fp in files_to_scan:
        if not fp.is_file() or ".git" in fp.parts:
            continue
        try:
            sandbox.resolve(sandbox.rel(fp))
            if fp.stat().st_size > 2 * 1024 * 1024:
                continue
            text, _ = detect_read_text(fp)
        except Exception:
            continue
        for idx, line in enumerate(text.splitlines(), start=1):
            if pattern.search(line):
                matches.append(
                    {
                        "path": sandbox.rel(fp),
                        "line": idx,
                        "text": line[:240],
                    }
                )
                if len(matches) >= max_matches:
                    truncated = True
                    break
        if truncated:
            break

    return {"query": query, "count": len(matches), "truncated": truncated, "matches": matches}


def validate_content(path: Path, content: str) -> str:
    """落盘前做基础语法校验（JSON / Python）。"""
    ext = path.suffix.lower()
    if ext == ".json":
        json.loads(content)
        return "JSON 语法校验通过"
    if ext == ".py":
        with tempfile.NamedTemporaryFile("w", suffix=".py", encoding="utf-8", delete=False) as tf:
            tf.write(content)
            tmp_name = tf.name
        try:
            py_compile.compile(tmp_name, doraise=True)
        finally:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
        return "Python 语法校验通过"
    return "文本编码校验通过"


def write_file(sandbox: Sandbox, rel_path: str, content: str, encoding: str = "utf-8") -> dict[str, Any]:
    target = sandbox.resolve(rel_path, allow_missing=True)
    if target.exists() and target.is_dir():
        raise IsADirectoryError(f"目标是目录，无法写入文件: {rel_path}")
    check_msg = validate_content(target, content)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding=encoding)
    return {
        "path": sandbox.rel(target),
        "bytes": target.stat().st_size,
        "lines": content.count("\n") + (1 if content else 0),
        "validation": check_msg,
    }


def apply_patch(
    sandbox: Sandbox,
    rel_path: str,
    target_text: str,
    replacement: str,
    replace_all: bool = False,
) -> dict[str, Any]:
    if not target_text:
        raise ValueError("target_text 不能为空。")
    target = sandbox.resolve(rel_path)
    if not target.is_file():
        raise IsADirectoryError(f"不是文件: {rel_path}")
    text, enc = detect_read_text(target)
    count = text.count(target_text)
    if count == 0:
        raise ValueError("未在文件中找到匹配的目标片段（请确认空白和缩进完全一致）。")
    if count > 1 and not replace_all:
        raise ValueError(f"找到 {count} 处相同片段，请提供更多上下文，或将 replace_all 设为 True。")
    new_text = text.replace(target_text, replacement) if replace_all else text.replace(target_text, replacement, 1)
    check_msg = validate_content(target, new_text)
    write_enc = "utf-8" if enc.startswith("utf-8") else enc
    target.write_text(new_text, encoding=write_enc)
    return {
        "path": sandbox.rel(target),
        "replacements": count if replace_all else 1,
        "validation": check_msg,
    }


def move_path(sandbox: Sandbox, src_rel: str, dst_rel: str) -> dict[str, Any]:
    src = sandbox.resolve(src_rel)
    dst = sandbox.resolve(dst_rel, allow_missing=True)
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(dst))
    return {"from": sandbox.rel(src), "to": sandbox.rel(dst)}


def delete_path(sandbox: Sandbox, rel_path: str) -> dict[str, Any]:
    target = sandbox.resolve(rel_path)
    if target == sandbox.root:
        raise SandboxError("禁止删除工作区根目录。")
    if target.is_dir():
        shutil.rmtree(target)
    else:
        target.unlink()
    return {"deleted": rel_path}
