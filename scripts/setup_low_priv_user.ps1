<#
可选进阶安全加固脚本：
创建一个仅对沙箱工作区与本项目目录有读写权限的低权限本地 Windows 账户（需管理员权限运行）。
日常使用不强制运行本脚本；如需更高隔离级别，再以管理员身份运行。
#>
param(
    [string]$UserName = "GeminiBridgeSvc"
)

$ErrorActionPreference = 'Stop'
$isAdmin = ([Security.Principal.WindowsPrincipal] [Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) {
    Write-Error "请右键“以管理员身份运行 PowerShell”后再执行此脚本。"
    exit 1
}

$proj = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$ws = Join-Path (Split-Path $proj -Parent) 'gemini-workspace'
$securePwd = Read-Host -AsSecureString "请为低权限账号 $UserName 设置密码"

if (-not (Get-LocalUser -Name $UserName -ErrorAction SilentlyContinue)) {
    New-LocalUser -Name $UserName -Password $securePwd -Description "Low-privilege account for Gemini Agent Bridge" -PasswordNeverExpires
}

icacls $ws /grant "${UserName}:(OI)(CI)M" /T | Out-Null
icacls (Join-Path $proj '.bridge_data') /grant "${UserName}:(OI)(CI)M" /T | Out-Null
icacls $proj /grant "${UserName}:(OI)(CI)RX" | Out-Null

Write-Host "配置完成。后续可用以下方式以低权限运行服务："
Write-Host "  runas /user:$UserName `"$proj\scripts\start.bat`""
