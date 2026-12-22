# Alpha量化 — 运维手册

> CLI 速查、定时脚本、环境变量配置、Git 规范。
> 最后更新：2026-11-30（新增 `intraday` 命令族速查、盘中环境变量、10:05 量能快照定时任务与 `.gitignore` 说明；口径见 `docs/intraday.md`）
> 2026-11-19（补充 Windows / WSL 双环境虚拟环境激活方式与 Python ≥3.12 要求）
> 历史：2026-06-21（L2行业评分升级到申万L2/131个细分行业；ETF独立三维评分体系 etf_agent+etf_config.json；portfolio 新增 theme_etf 出场路径；L3联动强势主题ETF补入选股池）
>
> **项目基础信息见 `docs/project.md`**
> **持仓管理设计详见 `docs/position_management.md`**

---

## 一、环境配置

### 1.1 环境变量（.env）

从 `.env.example` 复制后填写，不纳入 git：

```bash
cp .env.example .env
```

```bash
# 数据源
TUSHARE_TOKEN=        # Tushare Pro Token（已付费，必填）

# 盘中实时分析 intraday（可选；不填则用 config/settings.py 默认值，无需 Token）
INTRADAY_TIMEOUT=8    # 单次公开接口请求超时（秒）
INTRADAY_RETRY=2      # 失败重试次数

# 推送渠道（至少配置一个）
WECOM_WEBHOOK=        # 企业微信机器人 Webhook
SMTP_HOST=smtp.qq.com
SMTP_PORT=465
EMAIL_USER=
EMAIL_PASS=
EMAIL_TO=
TELEGRAM_TOKEN=       # 可选
TELEGRAM_CHAT_ID=     # 可选

# LLM（Agent 层，config/settings.py 已配置；接入 LLM 推理时填写）
DEEPSEEK_API_KEY=
QWEN_API_KEY=
WENXIN_API_KEY=       # 文心一言（备用）
OPENAI_API_KEY=       # 通过代理备用
OPENAI_BASE_URL=      # 代理地址
```

### 1.2 创建并激活虚拟环境

环境要求：**Python ≥ 3.12**（3.12 / 3.13 实测通过），Windows + Linux/WSL 均可运行。

**Linux / WSL：**

```bash
cd /home/wz/alpha-quant        # 或你的实际项目路径
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

**Windows（PowerShell）：**

```powershell
cd D:\workbuddy\alpha-quant     # 或你的实际项目路径
python -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt
```

> 本文后续命令示例均以 `python3 main.py ...` 表示（Linux 习惯）；
> Windows 激活虚拟环境后改用 `python main.py ...`，参数完全一致。
> 依赖含 `pyarrow`（parquet 读写，本地数据必需）与 `psutil`（跨平台进程检测）。

---

## 二、CLI 速查

### 数据管理

```bash
# market 域（主源：Tushare，自动降级 BaoStock）
python3 main.py init                              # 全量下载（stock+index+etf，2024-01-02起）
python3 main.py init --start 2023-01-01           # 指定起始日期
python3 main.py init --types stock                # 只下载A股
python3 main.py init --force                      # 强制覆盖（迁移/重建用，baostock基线备份在 data/market_baostock/）
python3 main.py update                            # 每日增量更新到今天
python3 main.py dbstats                           # 查看 market 域统计

# 扩展域
python3 main.py init-meta                         # 行业分类+申万指数+交易日历
python3 main.py init-fundamental                  # 季频财务数据（2024起）
python3 main.py init-fundamental --start-year 2022
python3 main.py init-macro                        # 宏观经济数据
python3 main.py update-macro                      # 增量更新宏观（含汇率/境外指标）
python3 main.py update-events                     # 增量更新事件域（E1 日历 + E2 减持/增持/质押/分红/回购；全市场按日期批量，约1-2min）
python3 main.py update-events --codes 000001 600519   # 只更新指定股票（秒级，常用于补某只）
python3 main.py init-moneyflow                    # 资金流与情绪（stock 2010起，其余 2024起）
python3 main.py init-moneyflow --types stock      # 只下载个股资金流
python3 main.py update-moneyflow                  # 增量更新 moneyflow 域（stock/margin 按交易日批量，约1min）
python3 main.py repair-moneyflow-ak               # AKShare 补齐大盘/行业资金流（约120交易日窗口）
python3 main.py update-hk-hold --codes 000001 600519   # 北向个股持股（hk_hold，季度披露，按代码）
python3 main.py update-hk-hold --from-portfolio       # 标的取自当前持仓
python3 main.py update-hk-hold --from-lhb 30          # 标的取自最近30个龙虎榜上榜交易日
python3 main.py init-hk                           # 首次下载港股 K 线（默认仅港股通标的）
python3 main.py update-hk                         # 增量更新港股 K 线
python3 main.py update-hk-valuation               # 更新港股 PE/PB/PCF（港股通，合并进 K 线）
python3 main.py update-hk-moneyflow               # 更新港股个股资金流（东财，滚动约100个交易日，按1.5s/只限速防封禁）
python3 main.py update-hk-financials              # 更新港股财务（三大报表+成长/杜邦）
python3 main.py update-hk-events                  # 更新港股分红事件（events E2）
python3 main.py update-hk-index                   # 更新港股主要指数（HSI/HSCEI/HSTECH；update-hk 已自动包含）
python3 main.py update-cn-pcf                     # 补充 A 股 pcf_ttm（百度市现率）
python3 main.py repair-etf-adj                    # 回填/刷新 ETF 后复权（修复份额折算断层；--codes 指定单只）
python3 main.py repair-etf-adj --from-qfq         # 一次性迁移：把存量前复权 ETF 历史乘以最新因子转为后复权
python3 main.py repair-hk-adj                     # 港股全量重抓后复权 hfq（保留估值列；--codes 指定单只）
python3 main.py backfill-adj-factor               # 回填 A 股个股 adj_factor 列（按交易日批量，供执行层反算原始价）
python3 main.py repair-kline --days 5              # 强制刷新最近5个自然日 A股K线（覆盖修复残缺/异常；--codes 可指定）
python3 -m tools.clean_price_chain                 # 预检 A 股停牌残留行与复权断链（只读）
python3 -m tools.clean_price_chain --apply         # 导出残留行+备份原文件后删除，并复检断链
python3 -m tools.price_chain_precheck              # 每日预检（只告警不改数据）：断链 + 涨跌幅超板块上限
python3 main.py repair-chain --dry-run             # 自动找出复权断链股票（close 环比与 pct_chg 不一致）
python3 main.py repair-chain                       # 对断链股票按 Tushare hfq 全量重抓并整表替换
python3 main.py repair-chain --codes 000430 920010 # 只修指定股票
python3 main.py update-index-valuation            # 回填主要宽基指数 PE_TTM/PB（--codes 可指定）
python3 main.py update-fund                       # Phase2：ETF 列表 + ETF→指数映射
python3 main.py update-fund --codes 510300 159915  # 指定 ETF 份额/净值/指数权重

# 全域更新
python3 main.py update-all                        # 全域：A股/港股K线+估值、meta、fundamental、factor、macro、moneyflow、events、A股PCF、fund（耗时长）
```

> ETF 后复权（2026-12-22 统一口径）：A 股/ETF/港股底层统一后复权，`hfq = raw × adj_factor`
> （港股为 `raw × adj_factor + adj_cash`）。`repair-etf-adj --from-qfq` 用于存量前复权迁移，
> 带防呆：已迁移代码记入 `data/meta/etf_hfq_migration.json` 重跑跳过，未记录的先用 Tushare
> `fund_daily` 原始价核对 `close/adj_factor`（一致跳过、不一致迁移、取不到则不缩放）；
> 日常 `repair-etf-adj` 只对缺 `adj_factor` 的旧文件补后复权，已有后复权文件不缩放历史。
> `update_daily.sh` 末尾的 `tools.price_chain_precheck` 只告警不判失败、不自动删数据。
> 指数估值：`index_dailybasic` 仅覆盖主要宽基/规模指数（15 个），其余指数会跳过。
> 资金流兜底：Tushare `moneyflow_mkt_dc/ind_dc` 无权限时，`update-moneyflow` 会自动
> 切到 AKShare/东财（约 120 交易日窗口）；也可手动 `repair-moneyflow-ak` 补齐。

### 数据直查（inspect）

```bash
# K线行情（支持代码或名称，名称模糊匹配；多候选时提示用户选择）
python3 main.py inspect kline 贵州茅台 --n 20
python3 main.py inspect kline 600519 --start 2026-01-01 --end 2026-06-16
python3 main.py inspect kline 000300 --type index
python3 main.py inspect kline 510300 --type etf --plot
python3 main.py inspect kline --codes 贵州茅台 000001 宁德时代         # 多只横向对比
python3 main.py inspect kline --codes 茅台 平安银行 --metric pct_chg   # 指定对比指标

# 个股资金流
python3 main.py inspect mf 茅台 --n 10
python3 main.py inspect mf --codes 贵州茅台 000001 --start 2026-05-01  # 多只对比
python3 main.py inspect mf 00700 --market hk --n 10                    # 港股资金流（主力/超大/大/中/小单）

# 行业资金流（支持名称精确/模糊匹配）
python3 main.py inspect ind 食品饮料 --n 20
python3 main.py inspect ind --codes 食品饮料 银行 半导体                # 多行业对比
python3 main.py inspect ind --all                                      # 全行业排名汇总（最新一天）
python3 main.py inspect ind --all --start 2026-06-01                   # 指定日期全行业汇总

# 宏观数据
python3 main.py inspect macro list                                     # 列出可用指标及新鲜度
python3 main.py inspect macro bond_yield --n 20
python3 main.py inspect macro vix --start 2026-01-01 --plot

# 基本面（季频财务）
python3 main.py inspect fundamental 贵州茅台                           # 默认 profit 表
python3 main.py inspect fundamental 茅台 --metric growth               # 成长指标
python3 main.py inspect fundamental 600519 --metric dupont --n 8       # 杜邦分析
python3 main.py inspect fundamental --metric list                      # 列出可用表
python3 main.py inspect fundamental --codes 茅台 平安银行 --metric profit  # 多只对比
python3 main.py inspect fundamental 00700 --market hk --metric dupont  # 港股财务（5 表：profit/balance/cashflow/growth/dupont）
```

inspect 通用参数：
- `--n N`：显示最近N条（默认20，不设 start/end 时生效）
- `--start YYYY-MM-DD` / `--end YYYY-MM-DD`：时间范围（优先于 --n）
- `--plot`：显示 matplotlib 图表（需安装 matplotlib）
- `--codes`：多个代码/名称，空格分隔
- `--metric`：对比指标（kline默认close，mf默认net_mf_amount，ind默认net_amount）

### Agent 工作流（暂无 CLI 入口）

```python
# agents 已实现（规则版），目前通过 Python 导入调用，尚未接入 main.py CLI：
from agents import run_daily_workflow
run_daily_workflow()              # check_data→scan→risk_filter→approval→orders→notify
from agents import check_and_update, recommend_daily_plan
```

### 分析

```bash
# 全市场扫描
python3 main.py scan                              # 今日全市场扫描（A股，全部策略）
python3 main.py scan --date 2026-06-16            # 指定日期
python3 main.py scan --types etf                  # 扫描 ETF（只跑 etf_momentum）
python3 main.py scan --types stock etf            # 同时扫描 A股 + ETF

# L3 独立验证（不经过 L1/L2）
python3 main.py scan --strategy ma_cross          # 单策略全市场
python3 main.py scan --strategy fundamental_value --industries 银行
                                                  # 单策略 + 行业名称（精确/模糊匹配）
python3 main.py scan --strategy growth_pick --industries 半导体 --industry-level L2
                                                  # 单策略 + 申万二级行业
python3 main.py scan --codes 招商银行 贵州茅台 宁德时代
                                                  # 所有策略 + 指定股票（支持名称）
python3 main.py scan --strategy ma_cross --codes 600519 000858
                                                  # 单策略 + 指定股票（代码或名称均可）
python3 main.py scan --industries 电子 医药生物   # 多行业（L1，名称自动解析）
```

scan 输出（BUY/WATCH 信号含操作建议列）：

| 列 | 说明 |
|---|---|
| 委托参考价 | 按信号类型智能计算（见委托价规则），附说明文字 |
| 建议股数 | `--codes` 模式：精确计算（含R倍数）；全市场模式：用7%止损估算（标注"估"） |
| 止损价 | `--codes` 模式：策略出场框架的 hard_stop；全市场模式：7%估算 |

配置仓 WATCH 信号：建议股数显示"配置仓"，止损价显示"基本面"。

# 缠论结构分析（日线 + 周线确认）
python3 main.py chan --code 000001                 # 笔/中枢/买卖点/周线方向
python3 main.py chan --code 000001 --level weekly  # 周线结构
python3 main.py chan --code 000001 --json          # 结构化输出
python3 main.py scan --strategy chan_theory --codes 000001
python3 main.py backtest --strategy chan_theory --codes 000004 --start 2024-01-01

# 参数说明
# --strategy: 策略 key（ma_cross/macd_rsi/vol_price_breakout/etf_momentum/
#              chan_theory/fundamental_value/deep_value/growth_pick），不传=全部
# --codes: 6位股票代码或名称，空格分隔；名称模糊匹配，多候选时列出供选择
# --industries: 申万行业代码或名称，与 --codes 互斥；模糊匹配多候选时列出
# --industry-level: L1/L2/L3（默认 L1）
# --date: 指定扫描日期（默认今日）

# 回测（支持基准对比 vs 沪深300）
python3 main.py backtest --strategy ma_cross
python3 main.py backtest --strategy ma_cross --start 2024-01-02 --end 2026-06-16
python3 main.py backtest --strategy etf_momentum --codes 510300 159919  # ETF回测
# 输出：总收益/年化/最大回撤/夏普/胜率/盈亏比 + 基准收益/超额收益(alpha)/beta

# 快速面板回测（P1-1，研究口径；quality_trend 全市场约 7 秒）
python3 main.py backtest --strategy quality_trend --fast \
  --start 2024-07-01 --end 2026-10-26

# 多 sleeve 组合回测（P1-2；默认 40/40/10/10，monthly 再平衡）
python3 main.py portfolio-backtest --start 2024-07-01 --end 2026-10-26
python3 main.py portfolio-backtest --rebalance daily --cost-mult 2
python3 main.py portfolio-backtest \
  --weights core=0.4,etf=0.4,b1=0.1,b2=0.1 \
  --max-drawdown 0.20 --cooldown 5

# Walk-forward / 参数平台（P1-3；结果自动写入 research/experiments.jsonl）
python3 main.py walkforward --strategy quality_trend \
  --start 2024-01-02 --end 2026-10-26
python3 main.py platform-check --strategy quality_trend \
  --start 2024-07-01 --end 2026-10-26
```

> `smart-money` 已并入 `capital-profiler`（actor/rank/scan）；旧命令 `python main.py smart-money ...` 仍可用（别名，会提示）。

### 席位字典（游资/量化识别）

```bash
# 从外部字典 xlsx 导入硬标签（默认 reference/A股龙虎榜席位资金画像字典.xlsx）
python3 main.py seat-dict import
# 构建/重估席位字典（硬标签锚定 + 行为聚类软标签；约 15-40s）
python3 main.py seat-dict build --window 6 --min-appearances 10
python3 main.py seat-dict build --window 3 --k 3 --t1-days 2     # 自定义窗口/簇数/T+1阈值
# 软标签收紧参数：--purity 0.6（硬标签纯度门槛）--soft-min-conf 0.7（软标签最低置信，低于不入库）
# 席位身份列带来源前缀：[硬]=数据源硬标签 / [软]=聚类软标签 / [规则]=规则匹配 / [推断]=别名推断
# 查询
python3 main.py seat-dict list --label 知名游资营业部 --top 30
python3 main.py seat-dict list --label 量化/程序化席位 --top 30
# 产出：data/smart_money/seat_dictionary.json/.csv/_report.md（已 gitignore，可重建）
#       并落地带日期快照 data/smart_money/snapshots/seat_dictionary_YYYYMMDD.json（保留最近60份）
# 每周脚本 update_weekly.sh 已自动执行 import + build（字典会衰减，定期重估）
```

### 资金画像（capital-profiler，统一入口）

> 统一入口，子命令：`stock` / `sector` / `actor` / `rank` / `scan`。
> 描述性行为追踪 + 综合画像，非预测信号，不构成投资建议。
> 前置：`update-moneyflow --types top_inst block_trade`；北向/ETF 数据按需 `--fetch`。

```bash
# ── 个股综合画像（主导资金/反馈/持续性/结构评分/资金明细 + 席位×主力一致性 + 日频主力）
python3 main.py capital-profiler stock --code 600519
python3 main.py capital-profiler stock --code 688256 --date 2026-09-01 --lookback 60
python3 main.py capital-profiler stock --code 000002 --format json
python3 main.py capital-profiler stock --code 000002 --hidden-main          # 未上榜给“隐性主力”弱结论
python3 main.py capital-profiler stock --code 600519 --with-seats            # 附席位身份与画像
python3 main.py capital-profiler stock --code 600519 --with-northbound       # 附北向跨期行为
python3 main.py capital-profiler stock --code 600519 --with-consensus        # 附多源资金合力/分歧

# ── 板块/ETF（Phase 2）
python3 main.py capital-profiler sector --code 801080 --sector-level L1   # 申万行业
python3 main.py capital-profiler sector --code 510300                     # ETF
python3 main.py capital-profiler sector --code 510300 --fetch             # ETF 数据缺失时按需拉取

# ── 资金主体（席位）画像：上榜频次/累计净买卖/上榜后N日胜率/持有周期/偏好板块
python3 main.py capital-profiler actor --name 机构专用
python3 main.py capital-profiler actor --name 深股通专用 --horizons 5,10,20
# 深度行为画像（收益幅度/盈亏比、触发原因、协同席位、时间衰减 + 规律总结）
python3 main.py capital-profiler actor --name "开源证券股份有限公司西安西大街证券营业部" --window 0 --detail
# --detail；--window 0=全部本地历史（默认12个月）

# ── 近期活跃资金主体榜（活动名册，非买入清单）
python3 main.py capital-profiler rank --window 3 --top 20

# ── 盘前：最近龙虎榜标的 + 席位历史画像（本次席位/跨股画像/本股历史其他上榜）
python3 main.py capital-profiler scan --days 1                      # 最近1个披露日
python3 main.py capital-profiler scan --days 3 --top 10             # 近3日，每股前10席位
python3 main.py capital-profiler scan --days 1 --sort pct --order desc --limit 10  # 涨幅前10
python3 main.py capital-profiler scan --days 1 --sort pct --order asc  --limit 10  # 降幅前10
python3 main.py capital-profiler scan --days 1 --sort net --limit 10               # |龙虎榜净额| 前10
python3 main.py capital-profiler scan --days 1 --with-capital --capital-top 10   # 附综合画像
python3 main.py capital-profiler scan --days 1 --markdown|--json
# --sort date(默认)/pct/net  --order desc/asc  --limit N（标的数，0=全部）

# 输出含：主导资金/反馈/持续性 + 席位×主力一致性(合力/对倒/隐性吸筹) + 日频主力背景
# 数据不足时如实返回“无法判断”（S1停牌/S3信号缺席/S4矛盾/S5样本不足）并给建议
# 设计见 docs/capital_profiler.md；大题为 Phase 3
```

### 交易辅助

```bash
python3 main.py orders                            # 查看待确认指令单
python3 main.py confirm <order_id>                # 确认指令单
python3 main.py cancel <order_id>                 # 取消指令单
```

### 持仓评估

持仓文件 `data/portfolio.json`（新格式，兼容旧格式纯列表）：

```json
{
  "total_capital": 2000000,
  "holdings": [
    {"code": "600519", "cost": 1520.0, "shares": 100,
     "position_type": "trading", "style": "momentum"},
    {"code": "601899", "cost": 28.55, "shares": 5000,
     "position_type": "config", "style": "value"},
    {"code": "512480", "cost": 2.10, "shares": 30000,
     "position_type": "trading", "style": "momentum"},
    {"code": "510300", "cost": 3.92, "shares": 20000,
     "position_type": "config", "style": "macro_allocation"},
     {"code": "512010", "cost": 1.65, "shares": 50000,
      "position_type": "config", "style": "industry_allocation",
      "industry": "801151.SI", "industry_level": "L2"},
     {"code": "159516", "cost": 1.00, "shares": 10000,
      "position_type": "config", "style": "theme_etf"}
   ]
}
```

可选字段说明：

| 字段 | 取值 | 说明 |
|---|---|---|
| `total_capital` | float | 账户总资金，用于仓位计算；不填默认 200 万 |
| `position_type` | trading/config | 不填按 style 推断 |
| `style` | 见下表 | 决定出场逻辑路径 |
| `asset_type` | stock/etf | 不填自动探测（先试 stock，再试 etf） |
| `industry` | 申万行业代码如 801151.SI | `industry_allocation` ETF 必填，用于读行业评分 |
| `industry_level` | L1/L2/L3 | `industry_allocation` 行业代码层级，默认 L2 |

ETF style 出场路径：

| style | 出场逻辑 | 数据来源 |
|---|---|---|
| `momentum` | ATR 技术止损 + 动量轮出 | etf_momentum 策略 |
| `industry_allocation` | 行业三维评分（景气/估值/资金流），默认 L2 粒度 | industry_agent.get_industry_score(level) |
| `macro_allocation` | L1 宏观 regime（crisis/risk_off 提示减仓） | strategy_agent.evaluate_market_condition() |
| `theme_etf` | ETF 三维综合评分（技术动量+估值代理+政策配置） | etf_agent.evaluate_etf() |

**细分主题 ETF（`theme_etf`）** 需在 `data/etf_config.json` 维护元数据：

```json
{
  "159516": {
    "name": "半导体材料设备ETF",
    "sw_l2_codes": ["801081.SI"],
    "theme": "半导体设备材料",
    "policy_outlook": "positive",
    "policy_tags": ["国产替代", "大基金三期"],
    "note": "判断依据备注",
    "benchmark": "000300"
  }
}
```

- `sw_l2_codes`：申万 L2 行业代码，双重用途——①估值分位代理（成员股 pe_ttm 聚合）②L3 联动（主题强势时在这些行业内选股）
- `policy_outlook`：政策展望 positive/neutral/negative（人工维护，季度更新）
- 估值数据为过渡方案（L2 成员股聚合代理）；后续升级 Tushare 积分可替换为 sw_daily/fund_portfolio 官方数据


```bash
python3 main.py portfolio                         # 评估今日持仓（分级操作表）
python3 main.py portfolio --date 2026-06-16       # 指定日期
python3 main.py portfolio --file my_pf.json       # 指定持仓文件
```

输出内容（改造后）：
- 每只持仓：现价/盈亏% + 出场逻辑类型 + R倍数 + 建议加仓股数
- **分级操作表**（技术仓）：take_1 / take_2 / soft_stop / hard_stop 四档价位，含仓位变化%和依据
- **基本面出场条件**（配置仓）：PE历史分位阈值 + 基本面恶化触发条件，无价格止损
- 委托参考价：按信号类型智能计算（见下方说明）
- 进场信号附加参考（与出场逻辑独立）

出场逻辑三层降级：
1. `position_type`+`style` 显式声明 → 对应策略的 `compute_exit_levels`
2. 策略认领（反向扫描信号最高分策略）
3. ATR 兜底（无认领时）

> **价格口径**：策略/回测/因子用后复权 hfq 计算；扫描信号输出、推送、指令单、持仓与出场价位展示统一换算为原始价（现价）。
> 换算用本地已存的 `adj_factor`/`adj_cash` 离线完成（`data/price_adjust.py`：`raw = close / adj_factor`；
> 港股 `raw = (close − adj_cash) / adj_factor`），不再在展示时联网拉 Tushare。

### 持仓管理工具

```bash
# 查看任意股票的出场框架（分级操作表）—— 不需要在持仓里
python3 main.py exit-levels 600519                        # 全部策略，用当前价
python3 main.py exit-levels 600519 --entry 1520           # 指定进场价
python3 main.py exit-levels 600519 --strategy ma_cross    # 只看趋势跟踪策略

# 仓位计算器（基于风险法）
python3 main.py position-size --entry 1680 --stop 1560
python3 main.py position-size --entry 30 --stop 27 --capital 3000000

# position-size 计算逻辑：
#   建议股数 = (total_capital × risk_per_trade) / (entry - stop) / 100 × 100
#   risk_per_trade 默认 1%（RISK_CONTROL.risk_per_trade），同时受单笔10%上限约束
```

### 委托参考价计算规则

scan 和 portfolio 均按以下规则给出买入委托参考价：

| 场景 | 委托价 | 说明 |
|---|---|---|
| 配置仓 WATCH | 昨收 × 0.998 | 分批建仓不追 |
| 涨停（当日涨幅≥9.8%） | 昨收 × 1.10 | 涨停排队价 |
| 强突破/趋势（score≥75） | 昨收 × 1.01 | 优先成交 |
| 均值回归（bollinger） | 昨收 × 0.997 | 限价等回调 |
| ETF 轮动 | 昨收 × 1.003 | 流动性好轻微溢价 |
| 普通信号 | 昨收 × 1.005 | 默认竞价 |

卖出委托参考价：昨收 × 0.995（统一）

### 数据状态

```bash
python3 main.py data-status                       # 各域数据新鲜度 + 后台更新进程实时进度
```

财务比率库（`fundamental/*`）在表中按**当前应披露的报告期**显示：列出抽样股票中达到该报告期的比例，
90% 及以上为正常。其余日频域仍按最新日期距今天数判断。

输出：各域最新日期/距今天数/状态（✓≤3天 / ⚠4~14天 / ✗>14天）  
若有后台 update/update-moneyflow 进程在跑，顶部实时显示其日志最后一行（含进度条）

### 盘中实时分析（intraday）

独立于日线库、免鉴权、只读；输出带数据截止时点与来源。

```bash
python3 main.py intraday status                   # 通道自检 + 市场状态（首次先跑）
python3 main.py intraday openvol                  # A股 + 港股开盘半小时量能 vs 历史（分别输出）
python3 main.py intraday openvol --market hk --days 30 --json
python3 main.py intraday openvol --date 2026-11-27 --no-snapshot   # 历史回放，不落库
python3 main.py intraday boards --query 半导体    # 查东财板块代码
python3 main.py intraday sector --board BK1036 --days 20
python3 main.py intraday realtime --code 600519 --period m5 --bars 20
python3 main.py intraday realtime --code 000001 --index              # 上证综指（指数需显式指定）
python3 main.py intraday snapshot                 # 10:05 后跑，累积历史基线
```

> `snapshot` 在 10:00 前拒绝写入当日，避免污染历史基线；目前**未接入** `main.py schedule`，
> 需手动或由外部定时任务每天 10:05 调用。口径、局限与双源验证方法见 `docs/intraday.md`。

### 服务

```bash
python3 main.py web                               # Web 看板 http://localhost:8888
python3 main.py schedule                          # 启动定时任务（收盘后自动更新+扫描）
```

### 开发工具

```bash
python3 tools/plot_kline.py 600519 000001 --start 2024-01-01   # K线图
python3 tools/plot_kline.py 600519 --chan                       # 日线叠加缠论笔/中枢/买卖点
python3 tools/test_init_flow.py                                 # init 流程端到端验证
python3 tools/wsl_space.py                                      # WSL 磁盘空间 + VHDX 大小看板（只读）
python3 tools/wsl_space.py --json                               # 同上，JSON 输出（可接监控）
python3 -m tools.data_quality_audit --limit 200                 # 数据质量抽样审计（P2-1）
```

> `wsl_space.py` 只读：展示 `/`、各 `/mnt/*` 盘用量 + `ext4.vhdx` 真实路径/大小/所在宿主盘可用空间
> （WSL 内 `df` 的可用量是虚拟盘上限，会高估；真实可增长受宿主盘剩余约束）+ 项目 `data/` 各域占用。
> 不写入、不压缩。可设 `WSL_VHDX_PATH` 显式指定 vhdx。

---

## 三、定时脚本

脚本位于 `scripts/`，需先激活虚拟环境。

### 盘中量能快照（交易日 10:05，建议）

把当日开盘半小时量能曲线累积进 `data/intraday/history.db`，突破东财分钟 K 线约 31 个交易日的回溯上限。**必须在 10:00 之后运行**（10:00 前 `snapshot` 会拒绝写入当日，避免污染基线）。目前尚未接入 `main.py schedule`，需手动或外部定时任务：

```bash
# Linux/WSL crontab（节假日会回放最近交易日，写入幂等）
5 10 * * 1-5 cd /path/to/alpha-quant && venv/bin/python3 main.py intraday snapshot >> logs/intraday.log 2>&1
```

Windows 用任务计划程序调用 `.venv\Scripts\python.exe main.py intraday snapshot`。

### 每日（收盘后，建议 17:30）

```bash
scripts/update_daily.sh
# 执行：[1]market K线(约2h) → [2]meta(周一init/其余update) → [3]moneyflow(约1min)
#         (个股资金流/龙虎榜汇总+席位明细 top_inst/大宗 block_trade/两融/行业/大盘/北向)
#       → [4]events(约1-2min；E2 按日期批量，含回购)
#       → [5]macro(含汇率/境外) → [6]update-hk(港股通) → [7]update-hk-valuation(约30m)
#       → [8]update-hk-moneyflow(约20m，按1.5s/只限速) → [9]update-hk-events(约15m)
#       → [10]factor（首批因子全量重算后追加新交易日） → scan(stock，默认注释)
# 注：北向个股持股 hk_hold 为季度披露且按代码逐只，不在每日脚本，见季度脚本
# 注：开始前做 Tushare 连通性预检（stock_basic >1000 只），失败直接退出，避免接口抖动空跑假成功
# 注：结束前核对 market/stock、moneyflow/stock 是否达到最近交易日，不达标退出码 1；
#     market/hk 因港A节假日不同仅告警（避免港休日误判整体失败）
# 注：单步失败不中断，末尾汇总；有失败或被跳过的步骤时退出码 1；输出同时写入 logs/update_daily.log
#     脚本带 flock 并发锁；若已有实例在跑（如手动更新）默认最多等待 3 小时再执行，
#     避免 17:30 定时任务被整天跳过；等待超时退出码 75（UPDATE_LOCK_WAIT 可调，0=不等待）
# 注：目标交易日按任务启动时刻快照：16:00 前启动只更新到上一交易日，即使任务跑到
#     收盘后也不改目标，当日数据由下一次运行补；K线/资金流共用该快照（TARGET_TRADE_DATE）
#     已有异常数据用 repair-kline 强制覆盖修复
#     港股 4 个步骤（K线/估值/资金流/分红）仅在盘中 09:30–16:15 跳过（避免盘中残缺 bar）；
#     收盘后、或跨夜到凌晨（已收盘）均正常执行，不再整天漏更
#     17:30 运行可拿到港股当日最终值；macro 的港股/境外当日 bar 次日刷新会自动覆盖修正
```

### 每周（周六 10:00）

```bash
scripts/update_weekly.sh
# 执行：[1]meta → [2]macro（含信用利差/LPR/SHIBOR） → [3]港股财务(约1h) → [4]A股PCF(约1-1.5h)
#       → [5]seat-dict import → [6]seat-dict build → [7]fund 域（ETF列表+映射）
#       → [8]A股财务原始科目 update-finstmt（按披露日历只补新披露的报告期，可断点续跑）
# 注：events 域在每日脚本中更新；ETF 份额/净值按需 update-fund --codes；单步失败不中断
# 注：财务原始科目默认自 2015-01-01 起；首次需全量抓取（约 3×5200 次接口调用、1 小时左右），之后每周只抓新披露的股票。
#     把 `--start` 改得更早会重抓全部股票以补齐历史（调用次数不变，详见 docs/data.md 2.11 节）。
#     披露高峰期（4 月下旬、8 月下旬）如需更及时，可手动执行 `python main.py update-finstmt`
```

### 每季度（季报披露后，约1月/4月/8月/10月）

```bash
scripts/update_quarterly.sh
# 执行：[1]A股 fundamental 域 update_db（更新财务比率）
#       → [2]北向个股持股 update-hk-hold --from-portfolio --from-lhb 30（季度披露，约数百只）
# 注：港股财务、A股财务原始科目在每周脚本中更新；单步失败不中断，末尾汇总
# 注：Windows 下可双击 scripts/run_update_quarterly.bat 运行（检查无实例在跑 → 清锁 → 启动），
#     日志见 logs/update_quarterly.log；退出码 0=全部成功 1=有失败或锁被占用
#     第 1 步结束时会复检财务比率库的新鲜度，仍有类型未达到当前应披露的报告期则该步记为失败
# 注：每日更新脚本会自动补齐该库，平时不需要手工运行季度脚本（见下「每日更新可靠性机制」）
```

> 每日、每周、每季度三个脚本均按脚本所在位置推导项目目录，并自动选择 Python
> （Windows `.venv` > Linux `venv` > 系统 `python3`），Git Bash 与 WSL 都可直接运行；
> 并发锁用 `mkdir` 实现（Windows 的 Git Bash 没有 `flock`）。

### 研究与回测检查（手动）

```bash
bash scripts/research_checks.sh
# 单测 + quality_trend --fast + portfolio-backtest + 数据质量审计
# 约 1 分钟；结果写入 research/experiments.jsonl

bash scripts/research_checks.sh --with-walkforward --with-platform
# 追加 3 折 walk-forward 与参数平台检查（约 +2 分钟）
```

### 用 crontab 配置自动运行

```bash
crontab -e

# 每个交易日 17:30 运行每日更新（脚本内部自带日志与并发锁；路径按实际安装位置修改）
30 17 * * 1-5 /home/wz/alpha-quant/scripts/update_daily.sh

# 每周六 10:00 运行每周更新
0 10 * * 6 /home/wz/alpha-quant/scripts/update_weekly.sh

# 每季度首月1日 09:00 运行季度更新
0 9 1 1,4,8,10 /home/wz/alpha-quant/scripts/update_quarterly.sh
```

### 每日更新可靠性机制

- **预检**：开始前用 Tushare `stock_basic` 校验（>1000 只）；失败直接退出，避免接口抖动被当成“0 更新”。
- **目标日快照**：按任务启动时刻确定 `TARGET_TRADE_DATE`（16:00 前=上一交易日，16:00 后=最近交易日）。
  整轮 K线/资金流共用该目标；即使跑到收盘后或跨夜，也不中途切换，当日数据留给下一次运行。
- **并发锁等待**：已有实例在跑时最多等待 3 小时（`UPDATE_LOCK_WAIT` 可调），避免定时任务被跳过；
  超时退出码 75。
- **收尾校验**：核对 `market/stock`、`moneyflow/stock` 的覆盖率是否达到 `TARGET_TRADE_DATE`（≥90%），
  不达标退出码 1；`market/hk` 因港A节假日不同仅告警。
  同时核对 A 股财务比率库五类数据是否达到**当前应披露的报告期**（抽样 300 只，达标比例 ≥90%，
  判定规则见 `docs/data.md` 2.3 节），不达标计入失败并退出码 1。
  **财务比率库自动补齐**：收尾校验之前，每日脚本先检查该库五类是否达到当前应披露的报告期；
  有未达标的类型时调用增量更新，只请求本地未达标的股票（BaoStock 会话在批量请求中途失效时，
  连续取空会触发重连，并在一轮结束后补抓一次，规则见 `docs/data.md` 2.3 节）。
  库已齐全时该步骤几秒内跳过；该步骤失败不中断后续步骤，并记入失败汇总。
  **与季度脚本互斥**：两个脚本的锁是分开的，而两者会写同一批文件。该步骤启动时如果季度脚本
  正在运行（`logs/update_quarterly.lock.d` 存在），先等待它结束，最多等 `UPDATE_QUARTER_WAIT` 秒
  （默认 3600）；超时则跳过本步骤并记入「跳过」，不记为失败，由下一次每日更新再补。
- **异常修复**：怀疑残缺/异常 K 线时用 `venv/bin/python3 main.py repair-kline --days 5` 强制覆盖；
  `--codes` 可只修指定标的。

### 用 APScheduler 运行（内置调度器）

```bash
python3 main.py schedule
# 在 tmux 中后台运行：
tmux new -s alpha_schedule
python3 main.py schedule
# Ctrl+B D 退出 tmux，保持后台运行
tmux attach -t alpha_schedule   # 重新连接
```

---

## 四、Git 规范

### 提交格式

```
feat:     新功能
fix:      Bug 修复
refactor: 重构（不改变功能）
test:     测试相关
docs:     文档更新
chore:    构建/依赖/配置等杂项
```

示例：
```bash
git add strategies/builtin/etf_momentum.py tests/test_strategies.py
git commit -m "feat: 新增 ETF 动量轮动策略"

git add docs/strategy.md
git commit -m "docs: 更新策略层文档，补充 ETF 动量策略说明"
```

### .gitignore 排除项

```
data/market/
data/intraday/          # intraday 快照库 history.db（运行时累积）
data/kline/
data/fundamental/
data/meta/
data/factor/
data/macro/
data/tushare/
data/processed/
data/orders/
data/.cache/
venv/
.env
logs/
__pycache__/
*.pyc
*.pyo
```

---

## 五、依赖管理

```bash
# 安装全部依赖
pip install -r requirements.txt

# 新增依赖后更新 requirements.txt
pip freeze > requirements.txt

# 主要依赖版本
akshare>=1.12.0
baostock>=0.8.8
pandas>=2.0.0
numpy>=1.24.0
pyarrow>=12.0.0
mplfinance>=0.12.0
matplotlib>=3.7.0
flask>=3.0.0
apscheduler<4
pytz
requests>=2.31.0
python-dotenv>=1.0.0
rich>=13.0.0
pytest
pytest-cov

# Agent 层依赖（已安装，agents/ 使用 langgraph 编排）
# langgraph            # 已安装；⚠️ 尚未写入 requirements.txt，需补充
# langchain            # LLM 接入时安装
# langchain-openai     # 兼容 DeepSeek/Qwen 的 OpenAI 格式接口（LLM 接入时安装）
```

---

## 六、常见问题

**K线下载卡死/进度停滞**
```bash
# 用 setsid 彻底脱离终端，避免被 job control 暂停
setsid venv/bin/python3 main.py init --force > logs/init_full.log 2>&1 < /dev/null &
tail -f logs/init_full.log
# 进度每50只打一次日志，watch 文件数监控：
watch -n 30 'ls data/market/cn/stock/*.parquet | wc -l'
```

**BaoStock 连接超时（降级模式）**
```bash
# 无 TUSHARE_TOKEN 时才走 baostock，配置 token 即可切回 tushare 主源
```

**AKShare 接口限流（429）**
```bash
# 正常现象，downloader 内置指数退避重试（最多3次）
```

**扫描耗时过长**
```bash
# 默认 20 线程，全市场约 83 秒
```

**Web 看板指令单重复显示**
```bash
# 临时处理：清空 data/orders/ 目录
```
