"""OAuth 2.1 + 6 位 PIN 授权流程、本机控制面板 API 与 MCP 端到端测试。"""
from __future__ import annotations

import base64
import hashlib
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from starlette.testclient import TestClient

from bridge.config import BridgeConfig
from bridge.panel import build_panel_app
from bridge.server import build_mcp_asgi_app, create_runtime


def _pkce_pair() -> tuple[str, str]:
    verifier = "test_pkce_verifier_1234567890_abcdefghijklmnopqrstuvwxyz"
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def test_full_oauth_pin_and_mcp_access(tmp_path: Path):
    cfg = BridgeConfig(workspace_dir=tmp_path / "ws", data_dir=tmp_path / "data")
    rt = create_runtime(cfg)
    (rt.sandbox.root / "hello.txt").write_text("你好 Gemini", encoding="utf-8")

    mcp_app = build_mcp_asgi_app(rt, enable_auth=True)
    creds = rt.oauth.get_credentials_info()
    verifier, challenge = _pkce_pair()

    with TestClient(mcp_app) as client:
        # 1. 未认证访问 /mcp 必须被拒绝 (401)
        r_unauth = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            headers={"Accept": "application/json, text/event-stream"},
        )
        assert r_unauth.status_code == 401

        # 2. 发起 /authorize -> 重定向到 /approve?req=...
        r_auth = client.get(
            "/authorize",
            params={
                "response_type": "code",
                "client_id": creds["client_id"],
                "redirect_uri": "https://gemini.google.com/callback",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "state": "xyz123",
                "scope": "mcp:tools",
            },
            follow_redirects=False,
        )
        assert r_auth.status_code == 302
        approve_loc = r_auth.headers["location"]
        req_id = parse_qs(urlparse(approve_loc).query)["req"][0]

        # 3. 输错 PIN 必须被拒绝
        r_bad_pin = client.post(
            "/approve",
            data={"req": req_id, "pin": "000000", "action": "approve"},
            follow_redirects=False,
        )
        assert r_bad_pin.status_code == 400

        # 4. 输对 PIN -> 重定向回回调地址并带上 authorization code
        r_ok_pin = client.post(
            "/approve",
            data={"req": req_id, "pin": creds["pin"], "action": "approve"},
            follow_redirects=False,
        )
        assert r_ok_pin.status_code == 302
        cb_qs = parse_qs(urlparse(r_ok_pin.headers["location"]).query)
        assert cb_qs["state"][0] == "xyz123"
        code = cb_qs["code"][0]

        # 5. 用 authorization code + client_secret + PKCE verifier 换取 access_token
        r_tok = client.post(
            "/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "client_id": creds["client_id"],
                "client_secret": creds["client_secret"],
                "redirect_uri": "https://gemini.google.com/callback",
                "code_verifier": verifier,
            },
        )
        assert r_tok.status_code == 200, r_tok.text
        token_data = r_tok.json()
        access_token = token_data["access_token"]
        assert access_token.startswith("gab_at_")

        # 6. 携带 Bearer token 调 MCP tools/list 与 tools/call(read_file)
        headers = {
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }
        r_list = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
            headers=headers,
        )
        assert r_list.status_code == 200, r_list.text
        assert "read_file" in r_list.text
        assert "extract_document" in r_list.text

        r_read = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "read_file", "arguments": {"path": "hello.txt"}},
            },
            headers=headers,
        )
        assert r_read.status_code == 200
        assert "你好 Gemini" in r_read.text

        # 7. 默认只读模式下调 write_file 应返回错误
        r_write_denied = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "write_file", "arguments": {"path": "x.txt", "content": "123"}},
            },
            headers=headers,
        )
        assert "只读模式" in r_write_denied.text

        # 8. 触发一键断网 -> 立刻返回 503
        rt.state.kill()
        r_killed = client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 4, "method": "tools/list", "params": {}},
            headers=headers,
        )
        assert r_killed.status_code == 503


def test_panel_api_and_dynamic_public_url(tmp_path: Path):
    cfg = BridgeConfig(workspace_dir=tmp_path / "ws", data_dir=tmp_path / "data")
    rt = create_runtime(cfg)
    panel = build_panel_app(rt)
    mcp_app = build_mcp_asgi_app(rt, enable_auth=True)

    with TestClient(panel) as pc, TestClient(mcp_app) as mc:
        r0 = pc.get("/")
        assert r0.status_code == 200
        assert "Gemini 本地工作区控制台" in r0.text

        r_arm = pc.post("/api/arm", json={"minutes": 15})
        assert r_arm.json()["state"]["write_armed"] is True

        r_pub = pc.post("/api/public-url", json={"public_url": "https://demo-pc.tailnet.ts.net"})
        assert r_pub.json()["ok"] is True

        # 验证 /.well-known/oauth-authorization-server 动态热更新为新公网域名
        r_wk = mc.get("/.well-known/oauth-authorization-server")
        assert r_wk.status_code == 200
        assert r_wk.json()["issuer"].rstrip("/") == "https://demo-pc.tailnet.ts.net"
