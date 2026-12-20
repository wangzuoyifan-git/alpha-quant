@echo off
REM 使用系统默认中文代码页GBK
REM ============================================================
REM  alpha-quant 每日数据更新 — 手工补跑脚本
REM  用途：中断后 / 需要立即更新时，手动跑一次每日更新
REM  做法：确保无实例在跑 -> 清锁 -> 启动 update_daily.sh
REM  补跑安全：update 域逐只从"本地最新日期+1天"补到目标日，中断后重跑自动续上，不重复不遗漏
REM ============================================================
setlocal
set "PROJ=D:\workbuddy\alpha-quant"

echo [1/3] 检查是否已有更新进程在跑...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$p = Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*update_daily.sh*' -and $_.Name -match 'bash' }; if ($p) { Write-Output '     已有更新在运行，先停止再补跑。'; exit 1 } else { Write-Output '     无运行中的更新'; exit 0 }"
if %errorlevel% neq 0 (
  echo 请先运行 stop_update.bat 停止现有更新，再补跑。
  pause
  exit /b 1
)

echo [2/3] 清理可能残留的锁...
if exist "%PROJ%\logs\update_daily.lock.d" rmdir /s /q "%PROJ%\logs\update_daily.lock.d"

echo [3/3] 启动每日更新（日志见 logs\update_daily.log）...
cd /d "%PROJ%"
"D:\Git\bin\bash.exe" --noprofile --norc -c "cd /d/workbuddy/alpha-quant && bash scripts/update_daily.sh"
echo.
echo 更新进程已结束，退出码=%errorlevel%
echo 0=全部成功  1=有失败/跳过  75=锁占用
pause
