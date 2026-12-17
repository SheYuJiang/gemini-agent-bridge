"""本机控制面板 API（仅监听 127.0.0.1:8766，绝不暴露到公网）。"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any, Callable

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route

from .server import BridgeRuntime

STATIC_DIR = Path(__file__).resolve().parent / "static"


def build_panel_app(
    rt: BridgeRuntime,
    *,
    on_public_url_changed: Callable[[str], None] | None = None,
    on_kill: Callable[[], None] | None = None,
) -> Starlette:
    async def index(_request: Request):
        return FileResponse(STATIC_DIR / "index.html")

    async def api_overview(_request: Request):
        pub = rt.config.public_url
        mcp_url = f"{pub}/mcp" if pub else f"http://{rt.config.mcp_host}:{rt.config.mcp_port}/mcp"
        return JSONResponse(
            {
                "state": rt.state.snapshot(),
                "workspace_dir": str(rt.config.workspace_dir),
                "public_url": pub,
                "mcp_url": mcp_url,
                "mcp_port": rt.config.mcp_port,
                "panel_port": rt.config.panel_port,
                "oauth": rt.oauth.get_credentials_info(),
                "snapshots": rt.snapshots.list_snapshots(limit=20),
                "logs": rt.audit.tail(limit=50),
                "sync_mappings_count": len(rt.sync.list_mappings()),
            }
        )

    async def api_arm(request: Request):
        body = await _safe_json(request)
        minutes = int(body.get("minutes", 30))
        snap = rt.state.arm(minutes)
        rt.audit.log("panel_arm", {"minutes": minutes}, ok=True, detail="已开启修改权限", actor="owner")
        return JSONResponse({"ok": True, "state": snap})

    async def api_disarm(_request: Request):
        snap = rt.state.disarm()
        rt.audit.log("panel_disarm", {}, ok=True, detail="已恢复只读模式", actor="owner")
        return JSONResponse({"ok": True, "state": snap})

    async def api_shell(request: Request):
        body = await _safe_json(request)
        enabled = bool(body.get("enabled", False))
        snap = rt.state.set_shell_enabled(enabled)
        rt.audit.log("panel_shell", {"enabled": enabled}, ok=True, detail="切换 Shell 开关", actor="owner")
        return JSONResponse({"ok": True, "state": snap})

    async def api_kill(_request: Request):
        snap = rt.state.kill()
        if on_kill:
            on_kill()
        rt.audit.log("panel_kill", {}, ok=True, detail="已触发一键断网", actor="owner")
        return JSONResponse({"ok": True, "state": snap})

    async def api_resume(_request: Request):
        snap = rt.state.resume()
        rt.audit.log("panel_resume", {}, ok=True, detail="已恢复连接（只读模式）", actor="owner")
        return JSONResponse({"ok": True, "state": snap})

    async def api_public_url(request: Request):
        body = await _safe_json(request)
        url = str(body.get("public_url", "")).strip().rstrip("/")
        if url and not (url.startswith("https://") or url.startswith("http://127.0.0.1")):
            return JSONResponse({"ok": False, "error": "公网地址必须以 https:// 开头"}, status_code=400)
        rt.config.public_url = url
        rt.config.save_settings()
        issuer = url or f"http://{rt.config.mcp_host}:{rt.config.mcp_port}"
        rt.oauth.set_issuer_url(issuer)
        if on_public_url_changed:
            on_public_url_changed(url)
        rt.audit.log("panel_public_url", {"public_url": url}, ok=True, detail="更新公网地址", actor="owner")
        return JSONResponse({"ok": True, "public_url": url, "mcp_url": f"{issuer}/mcp"})

    async def api_auth_method(request: Request):
        body = await _safe_json(request)
        method = str(body.get("auth_method", "client_secret_post"))
        try:
            rt.oauth.set_auth_method(method)
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        rt.audit.log("panel_auth_method", {"method": method}, ok=True, detail="更新认证方式", actor="owner")
        return JSONResponse({"ok": True, "oauth": rt.oauth.get_credentials_info()})

    async def api_rotate_pin(_request: Request):
        pin = rt.oauth.rotate_pin()
        return JSONResponse({"ok": True, "pin": pin, "oauth": rt.oauth.get_credentials_info()})

    async def api_revoke_all(_request: Request):
        n = rt.oauth.revoke_all_tokens()
        rt.audit.log("panel_revoke_all", {"revoked": n}, ok=True, detail="已吊销所有已授权令牌", actor="owner")
        return JSONResponse({"ok": True, "revoked": n, "oauth": rt.oauth.get_credentials_info()})

    async def api_reset_creds(_request: Request):
        info = rt.oauth.reset_credentials()
        rt.audit.log("panel_reset_creds", {}, ok=True, detail="已重新生成客户端 ID 与密钥", actor="owner")
        return JSONResponse({"ok": True, "oauth": info})

    async def api_snapshot_now(_request: Request):
        snap = rt.snapshots.create_snapshot(reason="手动备份快照")
        return JSONResponse({"ok": True, "snapshot": snap})

    async def api_rollback(request: Request):
        body = await _safe_json(request)
        snap_id = str(body.get("snapshot_id", "latest"))
        try:
            res = rt.snapshots.rollback(snap_id)
            rt.audit.log("panel_rollback", {"snapshot_id": snap_id}, ok=True, detail="工作区已回滚", actor="owner")
            return JSONResponse({"ok": True, "result": res})
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    async def api_open_workspace(_request: Request):
        try:
            if os.name == "nt":
                subprocess.Popen(["explorer", str(rt.config.workspace_dir)])
            return JSONResponse({"ok": True})
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    async def api_sync_in(request: Request):
        body = await _safe_json(request)
        raw_paths = body.get("paths") or []
        if isinstance(raw_paths, str):
            raw_paths = [p.strip() for p in raw_paths.splitlines() if p.strip()]
        try:
            res = rt.sync.sync_in(raw_paths)
            rt.audit.log("panel_sync_in", {"count": res["copied_count"]}, ok=True, detail="已导入到工作区", actor="owner")
            return JSONResponse({"ok": True, "result": res})
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    async def api_sync_preview(_request: Request):
        return JSONResponse({"ok": True, "preview": rt.sync.preview_sync_out()})

    async def api_sync_apply(request: Request):
        body = await _safe_json(request)
        try:
            res = rt.sync.apply_sync_out(confirm=bool(body.get("confirm", False)))
            rt.audit.log("panel_sync_out", {"applied": res["applied_count"]}, ok=True, detail="已写回原文件", actor="owner")
            return JSONResponse({"ok": True, "result": res})
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    routes = [
        Route("/", index, methods=["GET"]),
        Route("/api/overview", api_overview, methods=["GET"]),
        Route("/api/arm", api_arm, methods=["POST"]),
        Route("/api/disarm", api_disarm, methods=["POST"]),
        Route("/api/shell", api_shell, methods=["POST"]),
        Route("/api/kill", api_kill, methods=["POST"]),
        Route("/api/resume", api_resume, methods=["POST"]),
        Route("/api/public-url", api_public_url, methods=["POST"]),
        Route("/api/auth-method", api_auth_method, methods=["POST"]),
        Route("/api/rotate-pin", api_rotate_pin, methods=["POST"]),
        Route("/api/revoke-all", api_revoke_all, methods=["POST"]),
        Route("/api/reset-creds", api_reset_creds, methods=["POST"]),
        Route("/api/snapshot", api_snapshot_now, methods=["POST"]),
        Route("/api/rollback", api_rollback, methods=["POST"]),
        Route("/api/open-workspace", api_open_workspace, methods=["POST"]),
        Route("/api/sync/in", api_sync_in, methods=["POST"]),
        Route("/api/sync/preview", api_sync_preview, methods=["GET"]),
        Route("/api/sync/apply", api_sync_apply, methods=["POST"]),
    ]
    return Starlette(routes=routes)


async def _safe_json(request: Request) -> dict[str, Any]:
    try:
        data = await request.json()
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}
