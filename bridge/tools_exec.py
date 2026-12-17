"""两档沙箱执行器：默认仅 Python，Shell 需独立勾选；清洗环境变量、超时杀进程树、拦截高危命令。"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from .sandbox import Sandbox

# 仅透传必要的基础系统环境变量，避免泄露用户本机 API Key / Token / 密钥
_SAFE_ENV_KEYS = (
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "PATH",
    "PATHEXT",
    "OS",
    "NUMBER_OF_PROCESSORS",
    "PROCESSOR_ARCHITECTURE",
)

# 高危命令拦截规则（针对 Shell 完整档）
_DANGEROUS_PATTERNS = [
    re.compile(r"\b(format|diskpart|bcdedit|cipher|vssadmin|wbadmin)\b", re.IGNORECASE),
    re.compile(r"\b(shutdown|restart-computer|stop-computer|logoff)\b", re.IGNORECASE),
    re.compile(r"\b(reg\s+delete|reg\s+add|net\s+user|net\s+localgroup|icacls|takeown)\b", re.IGNORECASE),
    re.compile(r"\b(rm\s+-rf\s+/|del\s+/s\s+/q\s+[a-z]:\\|rmdir\s+/s\s+/q\s+[a-z]:\\)", re.IGNORECASE),
    re.compile(r"(invoke-webrequest|iwr|irm|curl|wget).*\|\s*(iex|invoke-expression|powershell|cmd|sh|bash)", re.IGNORECASE),
    re.compile(r"\\\\[A-Za-z0-9_.-]+\\", re.IGNORECASE),
]


def _build_clean_env(workspace: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    for k in _SAFE_ENV_KEYS:
        if k in os.environ:
            env[k] = os.environ[k]
    tmp_dir = workspace / ".bridge_tmp"
    tmp_dir.mkdir(exist_ok=True)
    env["TEMP"] = str(tmp_dir)
    env["TMP"] = str(tmp_dir)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _kill_process_tree(pid: int) -> None:
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
                check=False,
            )
        else:
            os.kill(pid, 9)
    except Exception:
        pass


def _run_subprocess(
    cmd: list[str],
    cwd: Path,
    env: dict[str, str],
    timeout_sec: int,
    max_output_chars: int,
) -> dict[str, Any]:
    timeout_sec = max(1, min(int(timeout_sec), 180))
    proc = subprocess.Popen(
        cmd,
        cwd=str(cwd),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    timed_out = False
    try:
        stdout, stderr = proc.communicate(timeout=timeout_sec)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_process_tree(proc.pid)
        try:
            stdout, stderr = proc.communicate(timeout=5)
        except Exception:
            stdout, stderr = "", ""

    def _clip(s: str) -> tuple[str, bool]:
        if len(s) > max_output_chars:
            return s[:max_output_chars] + "\n...(输出过长已截断)", True
        return s, False

    out_text, out_trunc = _clip(stdout or "")
    err_text, err_trunc = _clip(stderr or "")
    return {
        "exit_code": -1 if timed_out else proc.returncode,
        "timed_out": timed_out,
        "stdout": out_text,
        "stderr": err_text,
        "truncated": out_trunc or err_trunc,
    }


def run_python(
    sandbox: Sandbox,
    code: str | None = None,
    script_path: str | None = None,
    args: list[str] | None = None,
    timeout_sec: int = 60,
    max_output_chars: int = 12000,
) -> dict[str, Any]:
    if not code and not script_path:
        raise ValueError("必须提供 code 或 script_path 之一。")
    env = _build_clean_env(sandbox.root)
    tmp_file: Path | None = None
    try:
        if script_path:
            target = sandbox.resolve(script_path)
            if not target.is_file():
                raise FileNotFoundError(f"脚本不存在: {script_path}")
            cmd = [sys.executable, "-X", "utf8", str(target), *(args or [])]
        else:
            tmp_dir = sandbox.root / ".bridge_tmp"
            tmp_dir.mkdir(exist_ok=True)
            with tempfile.NamedTemporaryFile(
                "w", suffix=".py", dir=str(tmp_dir), encoding="utf-8", delete=False
            ) as tf:
                tf.write(code or "")
                tmp_file = Path(tf.name)
            cmd = [sys.executable, "-X", "utf8", str(tmp_file), *(args or [])]

        result = _run_subprocess(cmd, sandbox.root, env, timeout_sec, max_output_chars)
        result["runner"] = "python"
        return result
    finally:
        if tmp_file and tmp_file.exists():
            try:
                tmp_file.unlink()
            except OSError:
                pass


def check_shell_command_safe(command: str) -> None:
    if not command or not command.strip():
        raise ValueError("命令不能为空。")
    for pat in _DANGEROUS_PATTERNS:
        if pat.search(command):
            raise PermissionError(f"命令命中高危安全拦截规则，已拒绝执行: {pat.pattern}")


def run_shell(
    sandbox: Sandbox,
    command: str,
    timeout_sec: int = 60,
    max_output_chars: int = 12000,
) -> dict[str, Any]:
    check_shell_command_safe(command)
    env = _build_clean_env(sandbox.root)
    cmd = ["powershell", "-NoProfile", "-NonInteractive", "-Command", command]
    result = _run_subprocess(cmd, sandbox.root, env, timeout_sec, max_output_chars)
    result["runner"] = "powershell"
    return result
