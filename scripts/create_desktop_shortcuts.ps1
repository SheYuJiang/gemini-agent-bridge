﻿# 在当前用户的桌面创建两个快捷方式（自动读取 settings.json 中的工作区路径）
$ErrorActionPreference = 'Stop'
$desktop = [Environment]::GetFolderPath('Desktop')
$proj = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$settingsPath = Join-Path $proj '.bridge_data\settings.json'
$ws = Join-Path (Split-Path $proj -Parent) 'gemini-workspace'
if (Test-Path $settingsPath) {
    $cfg = Get-Content $settingsPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($cfg.workspace_dir) { $ws = $cfg.workspace_dir }
}
New-Item -ItemType Directory -Force -Path $ws | Out-Null

$wsh = New-Object -ComObject WScript.Shell

$sc1 = $wsh.CreateShortcut((Join-Path $desktop '启动 Gemini 助手.lnk'))
$sc1.TargetPath = Join-Path $proj 'scripts\start.bat'
$sc1.WorkingDirectory = $proj
$sc1.Description = '启动 Gemini 本地工作区 MCP 服务与控制面板'
$sc1.Save()

$sc2 = $wsh.CreateShortcut((Join-Path $desktop 'Gemini工作区.lnk'))
$sc2.TargetPath = $ws
$sc2.Description = '把要交给 Gemini 处理的文件复制进这个文件夹'
$sc2.Save()

Write-Host "已在桌面更新快捷方式："
Write-Host " - $(Join-Path $desktop '启动 Gemini 助手.lnk')"
Write-Host " - $(Join-Path $desktop 'Gemini工作区.lnk') -> $ws"
