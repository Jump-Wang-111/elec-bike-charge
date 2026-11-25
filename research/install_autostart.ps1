# 一键安装：令牌推送器开机自动后台运行（计划任务，隐藏窗口，断线自动重启）
# 以管理员或普通用户PowerShell运行均可; 重复运行会先清理旧任务
$ErrorActionPreference = "Stop"
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path

$pyw = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source
if (-not $pyw) {
    $py = (Get-Command python.exe -ErrorAction SilentlyContinue).Source
    if ($py) { $pyw = Join-Path (Split-Path $py) "pythonw.exe" }
}
if (-not $pyw -or -not (Test-Path $pyw)) {
    Write-Host "未找到 pythonw.exe，请确认Python已安装并在PATH中" -ForegroundColor Red
    exit 1
}

Unregister-ScheduledTask -TaskName "EvChargeTokenPush" -Confirm:$false -ErrorAction SilentlyContinue

$action = New-ScheduledTaskAction -Execute $pyw -Argument "-I `"$dir\token_pusher.py`""
$trigger = New-ScheduledTaskTrigger -AtLogOn
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit (New-TimeSpan -Days 3650)
Register-ScheduledTask -TaskName "EvChargeTokenPush" -Action $action -Trigger $trigger `
    -Settings $settings -Force | Out-Null
Start-ScheduledTask -TaskName "EvChargeTokenPush"

Write-Host ""
Write-Host "✓ 已注册并启动: 登录本机后自动后台运行(无窗口)" -ForegroundColor Green
Write-Host "  任务名: EvChargeTokenPush  (taskschd.msc 可查看)"
Write-Host "  卸载: 运行 本机自动运行-卸载.bat"
