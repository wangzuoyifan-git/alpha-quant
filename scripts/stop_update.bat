@echo off
REM 使用系统默认中文代码页GBK
REM ============================================================
REM  alpha-quant 每日数据更新 — 手工停止脚本
REM  用途：中断正在运行的更新（计划任务或手动启动的均可）
REM  做法：停调度 -> 按命令行特征找到 update_daily.sh 进程树 -> 级联杀 -> 清残留锁
REM  安全：只匹配命令行含 update_daily.sh 的进程，不碰其他 python/量化任务
REM ============================================================
setlocal
set "TASK=AlphaQuant_DailyDataUpdate"

echo [1/4] 停止计划任务调度...
schtasks /End /TN "%TASK%" >nul 2>&1
if %errorlevel%==0 (echo     已发出停止调度指令) else (echo     任务未在运行或无需停止)

echo [2/4] 查找更新进程树...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$p = Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*update_daily.sh*' -and $_.Name -match 'bash' }; if (-not $p) { Write-Output '     未发现运行中的更新进程'; exit 0 }; foreach ($x in $p) { Write-Output ('     找到 PID=' + $x.ProcessId + '  ' + $x.CommandLine); taskkill /PID $x.ProcessId /T /F >nul 2>&1 }; Write-Output '     已尝试级联终止更新进程树'"

echo [3/4] 清理残留锁...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$d='D:\workbuddy\alpha-quant\logs\update_daily.lock.d'; if (Test-Path $d) { Remove-Item -Recurse -Force $d -ErrorAction SilentlyContinue; Write-Output '     已清理锁目录' } else { Write-Output '     无残留锁' }"

echo [4/4] 完成。可稍后检查 logs\update_daily.log 确认停止位置。
echo.
pause
