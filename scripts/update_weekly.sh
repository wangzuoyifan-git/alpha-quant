#!/usr/bin/env bash
# =============================================================
# Alpha量化 — 每周数据更新脚本
# 建议在周六运行，更新行业分类、申万指数等低频数据
#
# crontab 配置示例（每周六 10:00 运行）：
#   0 10 * * 6 /path/to/alpha-quant/scripts/update_weekly.sh
# 脚本内部会 tee 到 logs/update_weekly.log，crontab 无需再重定向
#
# 说明：
#   - 单步失败不中断后续步骤，末尾汇总；有失败时退出码为 1
#   - events 域已在每日脚本中更新；港股财务/A股 PCF 数据量大，放周更
#   - 席位字典（游资/量化）会衰减，每周重建一次：先导入硬标签 xlsx（若有更新），
#     再基于最新 top_inst 行为聚类重估
#   - fund 域（ETF列表/映射）周更一次（ETF 份额/净值按需用 update-fund --codes 拉取）
#   - A 股财务原始科目（营收/归母净利/资本开支等）按披露日历只补新披露的报告期，可断点续跑
# =============================================================

set -uo pipefail

# 项目目录按脚本位置推导；Python 优先取 Windows venv，其次 Linux venv（Git Bash 与 WSL 通用）
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJ_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
LOG_DIR="${PROJ_DIR}/logs"
LOG_FILE="${LOG_DIR}/update_weekly.log"
LOCK_DIR="${LOG_DIR}/update_weekly.lock.d"

if [ -x "${PROJ_DIR}/.venv/Scripts/python.exe" ]; then
  PYTHON="${PROJ_DIR}/.venv/Scripts/python.exe"
elif [ -x "${PROJ_DIR}/venv/bin/python3" ]; then
  PYTHON="${PROJ_DIR}/venv/bin/python3"
else
  PYTHON="python3"
fi

# Windows Python 输出中文需 UTF-8，避免日志乱码
export PYTHONIOENCODING=utf-8

mkdir -p "${LOG_DIR}"
cd "${PROJ_DIR}"

exec > >(tee -a "${LOG_FILE}") 2>&1

echo "[$(date '+%Y-%m-%d %H:%M:%S')] 环境: PROJ_DIR=${PROJ_DIR}  PYTHON=${PYTHON}"

# 防止重复运行（mkdir 原子操作；Git Bash 没有 flock）
if ! mkdir "${LOCK_DIR}" 2>/dev/null; then
  echo "[$(date '+%Y-%m-%d %H:%M:%S')] 已有 update_weekly 实例在运行，本次退出"
  exit 1
fi
release_lock() { rmdir "${LOCK_DIR}" 2>/dev/null || true; }
trap release_lock EXIT HUP INT TERM

FAILED=()

run_step() {
  local name="$1"; shift
  echo ""
  echo "[$(date '+%H:%M:%S')] ${name}..."
  if "$@"; then
    echo "[$(date '+%H:%M:%S')] ${name} 完成"
  else
    local rc=$?
    echo "[$(date '+%H:%M:%S')] [警告] ${name} 失败（exit=${rc}），继续后续步骤"
    FAILED+=("${name}")
  fi
}

echo "========================================"
echo "[$(date '+%Y-%m-%d %H:%M:%S')] 每周更新开始"
echo "========================================"

# 1. meta 域（行业分类 + 申万指数 + 交易日历）
run_step "[1/8] 更新 meta 域" "${PYTHON}" -c "
from data.downloader_meta import MetaDownloader
MetaDownloader().update_db()
"

# 2. macro 域（月频数据 + 汇率/境外日频兜底）
run_step "[2/8] 更新 macro 域" "${PYTHON}" -c "
from data.downloader_macro import MacroDownloader
MacroDownloader().update_db()
"

# 3. 港股财务（三大报表 + 成长/杜邦指标，逐只拉取；约 1 小时）
run_step "[3/8] 更新港股财务" "${PYTHON}" main.py update-hk-financials

# 4. A 股 PCF 补充（百度市现率，全市场约 1-1.5 小时）
run_step "[4/8] 补充 A 股 PCF" "${PYTHON}" main.py update-cn-pcf

# 5. 席位字典硬标签导入（外部 xlsx；文件缺失则跳过，不阻断）
run_step "[5/8] 导入席位字典硬标签（xlsx）" "${PYTHON}" main.py seat-dict import

# 6. 席位字典重建（硬标签 + 行为聚类软标签；游资/量化识别，约 15-40s）
run_step "[6/8] 重建席位字典（游资/量化）" "${PYTHON}" main.py seat-dict build --window 6 --min-appearances 10

# 7. fund 域（ETF 列表 + ETF→跟踪指数映射；供板块/ETF 画像）
run_step "[7/8] 更新 fund 域（ETF列表+映射）" "${PYTHON}" main.py update-fund

# 8. A 股财务原始科目（利润表/现金流量表/财务指标；按披露日历只抓新披露的股票，可断点续跑。
#    首次运行需全量抓取约 1 小时，之后通常数十秒；需配置 TUSHARE_TOKEN）
run_step "[8/8] 更新 A 股财务原始科目" "${PYTHON}" main.py update-finstmt

echo ""
echo "========================================"
if [ "${#FAILED[@]}" -gt 0 ]; then
  echo "[$(date '+%Y-%m-%d %H:%M:%S')] 每周更新完成，但有失败步骤: ${FAILED[*]}"
  echo "========================================"
  exit 1
fi
echo "[$(date '+%Y-%m-%d %H:%M:%S')] 每周更新全部完成！"
echo "========================================"
