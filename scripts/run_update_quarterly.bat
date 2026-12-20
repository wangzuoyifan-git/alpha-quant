@echo off
REM 使用系统默认中文代码页GBK
REM ============================================================
REM  alpha-quant 季度数据更新 — 手工运行脚本
REM  用途：季报披露后（约1月/4月/8月/10月）更新 A 股财务比率库 + 北向个股持股
REM  做法：确保无实例在跑 -> 清锁 -> 启动 update_quarterly.sh
REM  说明：财务比率库没有计划任务，只能靠本脚本或手工命令更新。
REM        每日更新的收尾校验会发现该库停更并报失败，修复方式就是运行本脚本。
REM        BaoStock 需要 10030 端口；本脚本在 WorkBuddy 会话之外运行，不受其沙箱限制。
REM ============================================================
setlocal
set "PROJ=D:\workbuddy\alpha-quant"

echo [1/3] 检查是否已有季度更新进程在跑...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$p = Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*update_quarterly.sh*' -and $_.Name -match 'bash' }; if ($p) { Write-Output '     已有季度更新在运行，本次不重复启动。'; exit 1 } else { Write-Output '     无运行中的季度更新'; exit 0 }"
if %errorlevel% neq 0 (
  echo 季度更新仍在运行，请等它结束后再试。
  pause
  exit /b 75
)

echo [2/3] 清理可能残留的锁...
if exist "%PROJ%\logs\update_quarterly.lock.d" rmdir /s /q "%PROJ%\logs\update_quarterly.lock.d"

echo [3/3] 启动季度更新（日志见 logs\update_quarterly.log）...
cd /d "%PROJ%"
"D:\Git\bin\bash.exe" --noprofile --norc -c "cd /d/workbuddy/alpha-quant && bash scripts/update_quarterly.sh"
echo.
echo 季度更新进程已结束，退出码=%errorlevel%
echo 0=全部成功  1=有步骤失败（含财务比率库更新后仍未达到应披露的报告期）  75=已有实例在运行
pause
