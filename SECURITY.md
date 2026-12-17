# Security Policy / 安全策略

## Threat model / 威胁模型

This tool exposes a local MCP server to the **public internet** (via Tailscale Funnel or Cloudflare Tunnel) so that the Gemini web/mobile app can call it. By design it can read files, and — when you explicitly enable it — write files and run code on your machine.

本工具通过 Tailscale Funnel / Cloudflare Tunnel 把本地 MCP 服务暴露到公网。它可以读文件；在你主动开启后还能写文件、运行代码。

Protections in place / 已有的防护:

- OAuth 2.1 with a pre-provisioned Client ID/Secret; dynamic client registration is disabled. / 预置 Client ID/Secret，关闭动态注册。
- A one-time 6-digit PIN, shown only on the local control panel, is required to authorize a connection. / 授权需输入仅在本机面板显示的 6 位 PIN。
- Read-only by default; write/exec requires a timed "allow changes" window opened from the local panel (127.0.0.1 only). / 默认只读，写入/执行需在本机面板开启限时授权。
- Path sandbox (rejects `..`, absolute/UNC paths, symlinks/junctions), automatic snapshots before every change. / 路径沙箱 + 每次修改前自动快照。
- Python runs with a scrubbed environment and timeout. / Python 执行使用清洗后的环境变量并限时。

## Known limitations / 已知局限 (please read)

- **The shell command filter is a denylist, not a real sandbox.** Code run via `run_python` / `run_shell` executes with **your Windows user's permissions** and can touch any file that user can. Treat "allow changes" as granting code execution on your PC. For stronger isolation use a low-privilege user (`scripts/setup_low_priv_user.ps1`), a VM, or Windows Sandbox.
  Shell 命令过滤只是黑名单，不是真正的沙箱；执行的代码拥有当前 Windows 用户的全部权限。
- **Prompt injection**: documents in the workspace are untrusted input and may try to trick Gemini into calling tools. Do not put sensitive files in the workspace, keep the default read-only mode when not needed.
  提示词注入：工作区里的文件内容不可信，请勿放入敏感文件，不用时保持只读。
- Everything Gemini reads is sent to Google's servers.
- The OAuth store is encrypted with Windows DPAPI only on Windows; elsewhere it falls back to plain base64.
- No third-party security audit has been performed.

## Reporting a vulnerability / 报告漏洞

Please **do not** open a public issue for security problems. Use GitHub's private vulnerability reporting ("Security" tab -> "Report a vulnerability") on this repository.

请勿在公开 issue 中披露安全问题，请使用本仓库的 GitHub 私密漏洞报告功能。
