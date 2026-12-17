"""统一启动器：同时运行 MCP 服务 (127.0.0.1:8765) 与本机控制面板 (127.0.0.1:8766)。"""
from __future__ import annotations

import argparse
import asyncio
import webbrowser

import uvicorn

from .config import BridgeConfig
from .panel import build_panel_app
from .server import build_mcp_asgi_app, create_runtime


async def serve_all(config: BridgeConfig, *, open_browser: bool = True, enable_auth: bool = True) -> None:
    rt = create_runtime(config)
    mcp_app = build_mcp_asgi_app(rt, enable_auth=enable_auth)
    panel_app = build_panel_app(rt)

    mcp_server = uvicorn.Server(
        uvicorn.Config(
            mcp_app,
            host=config.mcp_host,
            port=config.mcp_port,
            log_level="info",
        )
    )
    panel_server = uvicorn.Server(
        uvicorn.Config(
            panel_app,
            host=config.panel_host,
            port=config.panel_port,
            log_level="warning",
        )
    )

    panel_url = f"http://{config.panel_host}:{config.panel_port}"
    print("=" * 60)
    print("Gemini Agent Bridge 已启动")
    print(f"  本机控制面板 (请用浏览器打开): {panel_url}")
    print(f"  本地 MCP 端口 (给隧道转发用)  : http://{config.mcp_host}:{config.mcp_port}/mcp")
    print(f"  沙箱工作区目录                : {config.workspace_dir}")
    print("=" * 60)

    if open_browser:
        async def _open_later():
            await asyncio.sleep(1.2)
            try:
                webbrowser.open(panel_url)
            except Exception:
                pass
        asyncio.create_task(_open_later())

    await asyncio.gather(mcp_server.serve(), panel_server.serve())


def main() -> None:
    parser = argparse.ArgumentParser(description="启动 Gemini Agent Bridge（MCP 服务 + 本机控制面板）")
    parser.add_argument("--no-browser", action="store_true", help="启动时不自动打开浏览器")
    parser.add_argument("--public-url", default="", help="指定公网 HTTPS 地址（如 Tailscale Funnel 地址）")
    args = parser.parse_args()

    cfg = BridgeConfig.load()
    if args.public_url:
        cfg.public_url = args.public_url.strip().rstrip("/")
        cfg.save_settings()
    asyncio.run(serve_all(cfg, open_browser=not args.no_browser))


if __name__ == "__main__":
    main()
