# Gemini Agent Bridge

[English](#english) | [中文](#中文)

> **Unofficial project. Not affiliated with or endorsed by Google.** It uses the custom MCP connector feature that the Gemini app provides.

<a id="english"></a>
## English

Expose a sandboxed local folder to the **Gemini web/mobile app** as a remote MCP server, so Gemini can read documents, view images, edit files and run Python on your Windows PC, using your Gemini app quota.

```
Gemini app --HTTPS/OAuth 2.1--> Tailscale Funnel / Cloudflare Tunnel --> local MCP server (127.0.0.1:8765) --> sandbox folder
                                                         local control panel (127.0.0.1:8766, never exposed)
```

**Features**
- Streamable-HTTP MCP server (`mcp` 2.x) with OAuth 2.1 (pre-provisioned client ID/secret + PKCE + 6-digit PIN approval)
- Tools: `list_dir`, `tree`, `read_file` (paged), `search`, `extract_document` (PDF/DOCX/PPTX/XLSX), `read_image` (auto-compressed), `write_file`, `apply_patch`, `move_path`, `delete_path`, `history`, `diff`, `rollback`, `run_python`, `run_shell`, `status`
- Read-only by default; timed "allow changes" and a separate Shell switch, controlled from a local web panel
- Automatic content-addressed snapshots before every change, one-click rollback
- Kill switch, token revocation, audit log, quota-saving read limits

**Quick start (Windows, Python 3.13+)**
```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m bridge.runner      # opens the control panel
# in another terminal: tailscale funnel --bg 8765   (or cloudflared tunnel --url http://127.0.0.1:8765)
```
Then paste the public `https://.../mcp` URL, client ID and secret from the panel into Gemini: Settings -> Connected apps -> Custom -> MCP server. The detailed walkthrough below is in Chinese.

> [!WARNING]
> This exposes your machine to the public internet and can execute code when you enable it. Read [SECURITY.md](SECURITY.md) first. Provided "as is", no warranty, no guaranteed maintenance. Never put secrets or private files in the workspace. Never commit `.bridge_data/`.

License: [MIT](LICENSE)

---

<a id="中文"></a>
## 中文

# Gemini 本地工作区助手（Gemini Agent Bridge）新手使用指南

这个工具可以把你的 **Gemini 网页/手机 App（消耗 Gemini 订阅额度，不花 Antigravity 额度）** 安全连接到你电脑上的一个专用工作文件夹，让 Gemini 帮你读文档、看图片、改代码、跑 Python，并且随时可以一键还原或一键断网。

---

## 第一步：安装公网隧道工具（二选一）

因为 Gemini 跑在谷歌云端，需要一个 `https://` 网址才能连回你的电脑。任选下面一种即可：

### 方案 A（首选）：Tailscale Funnel（网址固定，长期省心）
1. 去官网下载并安装 Tailscale Windows 版：https://tailscale.com/download/windows
2. 安装后点击任务栏右下角 Tailscale 图标登录账号。
3. 打开 Tailscale 网页管理台（https://login.tailscale.com/admin/dns），按页面提示开启 **MagicDNS** 与 **HTTPS Certificates**，并在 Access Controls 中启用 **Funnel**（按官方引导点开启即可）。
4. 打开 PowerShell（或命令提示符），输入下面这行命令并回车：
   ```powershell
   tailscale funnel 8765
   ```
5. 窗口里会出现一个 `https://xxxx.ts.net` 开头的网址，**先留着别关窗口**。

### 方案 B（备选，如果国内连 Tailscale 太慢）：Cloudflare Tunnel
1. 打开 PowerShell，安装 `cloudflared`（或去 Cloudflare 官网下载 Windows 版 `cloudflared.exe`）：
   ```powershell
   winget install --id Cloudflare.cloudflared
   ```
2. 运行下面这行命令（无需注册 Cloudflare 账号，免费临时域名）：
   ```powershell
   cloudflared tunnel --url http://127.0.0.1:8765
   ```
3. 窗口里会出现一个 `https://xxxx.trycloudflare.com` 开头的网址，**留着别关窗口**。
   > 注意：临时域名每次重启 `cloudflared` 都会变，变了之后去控制面板和 Gemini 更新一下网址即可。

---

## 第二步：启动本机服务并打开控制面板

1. 双击桌面上的 **「启动 Gemini 助手」** 图标。
2. 几秒后浏览器会自动打开本机控制面板：`http://127.0.0.1:8766`（这个页面**只有你自己电脑能打开**，外网访问不到）。
3. 把第一步拿到的 `https://...` 网址粘贴到面板第 2 栏的输入框里，点击 **「保存公网网址」**。

---

## 第三步：在 Gemini 网页里绑定（只需做一次）

1. 打开 `https://gemini.google.com`，进入 **设置 → 已连接的应用 → + 自定义（连接到 MCP 服务器）**。
2. 回到本机控制面板，依次点 **「复制」** 填进 Gemini 弹窗：
   - **MCP 服务器网址** → 粘贴面板里的 `https://.../mcp`
   - 点开 **「其他设置」**
   - **客户端 ID** → 粘贴面板里的 `OAuth 客户端 ID`
   - **客户端密钥** → 粘贴面板里的 `OAuth 客户端密钥`
3. 点击 **「下一步」**，网页会跳到你本机的中文授权确认页。
4. 把本机控制面板第 3 栏里醒目的 **6 位数字 PIN 码** 填进去，点击 **「确认授权给 Gemini」**。
5. 看到跳转回 Gemini 并提示连接成功，就大功告成了！

> 如果点“下一步”后提示 `client_secret` 校验失败，在本机控制面板把“令牌校验方式”从 `client_secret_post` 切换为 `client_secret_basic` 再试一次即可。

---

## 日常怎么用（非常简单）

1. **放文件**：双击桌面上的 **「Gemini工作区」** 文件夹，把你想让 Gemini 处理的文件（Word、PDF、PPT、Excel、图片、代码等）**复制进去**。
2. **让它读文件**：直接去 Gemini 聊天里说（例如：`查看工作区里有什么文件，帮我总结 xxx.pdf`）。此时工作区默认是**只读模式**，绝对安全。
3. **让它改文件或跑 Python**：需要它修改文件或运行代码时，切回本机控制面板点一下 **「允许修改（30 分钟）」**，到期会自动恢复只读。
4. **改坏了怎么办**：Gemini 每次改文件前都会自动备份，去控制面板第 4 栏点 **「还原到此版本」** 就能立刻撤回。
5. **用完了**：点控制面板的 **「一键断网」**，或直接关掉黑框窗口和隧道窗口即可。

---

## 安全提醒
- **不要把密码、银行卡、机密合同或他人隐私文件**放进工作区（Gemini 读取文件时会把内容发给谷歌服务器处理）。
- 平时不要勾选“允许运行 Shell 命令行”，只用默认的 Python 执行就足够处理绝大多数文档、表格和代码任务。
- 如需更高隔离级别，可右键以管理员身份运行 `scripts/setup_low_priv_user.ps1` 配置独立低权限 Windows 账户。
