# Alpha量化 - A股日线级别量化分析系统

## 项目结构

```
alpha-quant/
├── main.py                 # 主入口（CLI）
├── requirements.txt        # 依赖清单
├── .env.example            # 环境变量模板
├── config/
│   └── settings.py         # 全局配置
├── intraday/               # 盘中实时分析（只读公开接口 + SQLite 快照）
│   ├── session.py          # 交易时段与交易日历
│   ├── sources.py          # 腾讯/东财公开行情通道
│   ├── history.py          # 快照库持久化
│   ├── open_volume.py      # 开盘半小时量能与历史分位
│   ├── sector.py           # 板块封单率/开盘率
│   ├── realtime.py         # 实时 K 线与资金流
│   └── report.py / cli.py  # 渲染与子命令编排
├── docs/
│   └── intraday.md         # 盘中分析设计口径（另有 20+ 专题文档）
├── chan/                   # 缠论结构分析（包含/分型/笔/中枢/买卖点/周线确认）
├── agent_tools/            # Agent Tool Layer（含 chan_tools）
├── data/
│   ├── fetcher.py          # 多源数据获取（AKShare/BaoStock/Tushare）
│   ├── cache/              # 本地缓存
│   ├── raw/                # 原始数据
│   ├── processed/          # 处理后数据 & 信号存档
│   └── intraday/           # 盘中快照库 history.db（运行时生成，已 gitignore）
├── strategies/
│   ├── base.py             # 策略基类 & Signal 数据结构
│   ├── builtin/
│   │   ├── ma_cross.py          # 均线金叉 / 趋势跟踪
│   │   ├── macd_rsi.py          # MACD+RSI 均值回归
│   │   ├── vol_price_breakout.py # 量价突破
│   │   ├── etf_momentum.py      # ETF 动量轮动
│   │   ├── chan_theory.py       # 缠论三买/三卖
│   │   ├── fundamental_value.py # 质量价值（B1）
│   │   ├── deep_value.py        # 深度价值（B2）
│   │   └── growth_pick.py       # 成长筛选（B3）
│   └── custom/             # 放置自定义策略（继承 BaseStrategy）
├── engine/
│   └── scanner.py          # 全市场并发扫描引擎
├── backtest/
│   └── engine.py           # 历史回测引擎
├── signals/
│   └── manager.py          # 信号持久化管理
├── notifier/
│   └── push.py             # 多渠道推送（企业微信/邮件/Telegram）
├── trader/
│   └── assistant.py        # 半自动交易辅助（指令单管理）
├── web/                    # Web 看板静态资源（可选；看板 HTML 内嵌于 main.py，无此目录也可运行）
├── logs/                   # 运行日志
└── data/orders/            # 交易指令单存档
```

## 快速开始

### 0. 环境要求

- **Python ≥ 3.12**（已在 3.12 / 3.13 实测通过）
- 支持 **Linux / WSL** 与 **Windows** 双环境，路径均用 `pathlib` 处理，数据为 parquet 格式（依赖 `pyarrow`）

### 1. 创建虚拟环境并安装依赖

**Linux / WSL：**

```bash
cd alpha-quant
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

**Windows（PowerShell 或 Git Bash）：**

```powershell
cd alpha-quant
python -m venv .venv
.\.venv\Scripts\activate        # PowerShell
# 或 Git Bash: source .venv/Scripts/activate
pip install -r requirements.txt
```

> 依赖含 `pyarrow`（parquet 读写）、`psutil`（跨平台进程检测），安装需联网；
> 若默认 PyPI 源不通，可换用可用的镜像源。

### 2. 配置环境变量

```bash
cp .env.example .env
# 编辑 .env，填写 Token、Webhook、邮件等配置
```

### 3. 常用命令

以下命令均在**已激活的虚拟环境**中执行（Windows / Linux 命令一致）。

```bash
# 全市场扫描（今日）
python main.py scan

# 指定日期扫描
python main.py scan --date 2024-11-01

# 策略回测（默认 MACD+RSI）
python main.py backtest

# 指定策略和时间段回测
python main.py backtest --strategy ma_cross --start 2022-01-01 --end 2024-01-01

# 缠论结构分析（日线 + 周线确认）
python main.py chan --code 000001
python main.py chan --code 000001 --level weekly --json
python main.py scan --strategy chan_theory --codes 000001
python main.py backtest --strategy chan_theory --codes 000004 --start 2024-01-01

# 可选策略: ma_cross | macd_rsi | vol_price_breakout | etf_momentum |
#           chan_theory | fundamental_value | deep_value | growth_pick

# 查看待确认指令单
python main.py orders

# 确认 / 取消指令单
python main.py confirm <order_id>
python main.py cancel  <order_id>

# 启动 Web 看板（默认 http://localhost:8888）
python main.py web

# 启动定时调度（收盘后自动扫描）
python main.py schedule
```

## 盘中实时分析（intraday）

`intraday` 命令族独立于日线库，直连**免鉴权公开行情接口**，无需 Token、无需付费。

> 完整设计、接口字段、口径推导、踩坑与验证方法见 [`docs/intraday.md`](docs/intraday.md)。

| 通道 | 用途 | 说明 |
|---|---|---|
| 腾讯 `qt.gtimg.cn` / `web.ifzq.gtimg.cn` / `ifzq.gtimg.cn` | 实时快照、分时、分钟 K 线 | 腾讯自选股 MCP 只能在 WorkBuddy 会话内调用，独立 CLI 直连同源公开接口 |
| 东方财富 `push2` / `push2his` / `push2ex` | 5 分钟 K 线历史、资金流、涨停/炸板池、板块成分 | 免费；资金流与封单为行情商按委托单分档推算口径 |
| 本地 `data/market/cn/stock/*.parquet` | 最近收盘日 + 历史开盘率 | 统一用 `open/preclose` 回算，保证同源同算法；不依赖网络 |

```bash
# 通道自检 + 市场状态（建议第一次先跑）
python main.py intraday status

# 1) A股 / 港股开盘半小时成交量与历史比对（分别输出，不做横向比较）
python main.py intraday openvol
python main.py intraday openvol --market hk --days 30 --json
python main.py intraday openvol --date 2026-11-27       # 历史回放

# 2) 指定板块封单率 / 开盘率与历史比对
python main.py intraday boards --query 半导体            # 查板块代码
python main.py intraday sector --name 半导体
python main.py intraday sector --board BK0447 --days 20 --json

# 3) 盘中实时 K 线 + 资金流
python main.py intraday realtime --code 600519 --period m5 --bars 20
python main.py intraday realtime --code 00700 --market hk --json
python main.py intraday realtime --code 000001 --market cn --index  # 上证综指

# 每日 10:05 后跑一次，把量能曲线落库以突破接口 31 日回溯上限
python main.py intraday snapshot
```

**口径与已知局限（读数据前必看）**

- 时间统一北京时间（UTC+8）；输出带数据截止时点与数据源。盘前/休市时涨停池、实时资金流、今开字段为空属正常，命令会标注「最近交易日回放」。
- 5 分钟 K 线时间戳是**结束时刻**，开盘半小时 = `09:35 ~ 10:00` 六根之和；盘中会把历史窗口截断到与当日相同的分钟数，避免假放量。
- A股量能 = 上证综指 + 深证综指成交额（含沪深 A 股，**不含北交所 / ETF / 债券**）；港股量能 = 恒生指数成交额（**恒指成分股口径，非港股全市场**），两者绝对值不可横向比较。
- 「封单率」/「开盘率」存在多种口径，命令**全部输出**：`封单额/流通市值`、`封单额/成交额`、`封板率(封住/(封住+炸板))`、`高开率(今开>昨收占比)`、`高开≥2%占比`、`平均开盘涨幅`。
- 板块成分股是**当前成分**，历史回看存在幸存者偏差；涨停池 `qdate` 是查询日而非数据日，已忽略。港股无涨跌停，封单类指标不适用。
- 开盘率当日与历史**统一取本地日线库 `open/preclose`**（同源同算法）；盘前实时快照的今开会在上一日快照与今日竞价价间切换，与封单池数据日期可能不一致，故不参与分位。
- **盘中本地库尚无当日日线**（收盘后才更新）：`sector` 回退到**最近收盘日**做同口径比对并标明「最近交易日回放（非实时）」，实时 `clist` 快照单列「盘中实时快照参考」，**不参与历史分位**。盘中涨停池是时点值，不可与全天收盘历史比分位。
- 各标的本地日线库截止日可能不一致，输出显示「有效样本 N/M」；滞后时先跑 `python main.py update`。小板块涨停样本常不足 5 天，命令会提示分位不可靠。
- `snapshot` 在 **10:00 之前拒绝写入当日**，避免把进行中的 K 线误存成完整半小时、污染历史基线；建议每日 10:05 跑一次（目前**未**接入 `schedule`）。
- 实时 K 线三级降级：东财分钟 K 线 → 腾讯 `mkline` → 腾讯分时累计差分（后者为**近似 OHLC**，会标记 `approx`，不可用于精确形态判断）；最后一根 K 线未走完，数值持续变动。指数需显式 `--index`，避免 `000001` 等代码歧义。
- **极端分位值建议双源交叉验证**：用腾讯 `qt.gtimg.cn` 快照累计成交额对账东财 5 分钟 K 线逐根累加（方法见 `docs/intraday.md` 第八节）。量能分位是相对自身历史的统计量，**不含方向信息，放量 ≠ 上涨**。
- 东财分钟 K 线接口有约 1488 根硬上限（≈31 个交易日），靠 `snapshot` 每日落 SQLite (`data/intraday/history.db`) 长期累积；涨停池按日回补并缓存，空池不落库（避免把盘前空数据当历史事实）。
- 数据源分歧时保留各自来源、不静默取一（实测涨停家数在东财涨停池与腾讯自选股 MCP 间存在口径差异）。三项需求都不需要 Level-2；只有逐笔成交、十档委托、真实席位/主力标识才需付费行情。

## 自定义策略

在 `strategies/custom/` 下新建 Python 文件，继承 `BaseStrategy`：

```python
from strategies.base import BaseStrategy, Signal
from typing import List
import pandas as pd

class MyStrategy(BaseStrategy):
    name = "我的策略"
    description = "自定义策略描述"

    def generate_signals(self, df: pd.DataFrame, code: str, name: str) -> List[Signal]:
        # df 包含列: date, open, high, low, close, volume, amount, pct_chg
        last = df.iloc[-1]
        signals = []
        # 写你的选股逻辑...
        return signals
```

然后在 `main.py` 中注册：

```python
from strategies.custom.my_strategy import MyStrategy
engine.register_strategy("my", MyStrategy())
```

## 内置策略说明

| 策略 Key | 名称 | 核心逻辑 |
|---|---|---|
| `ma_cross` | 趋势跟踪 | MA5 上穿 MA20 + ADX 趋势确认 + 资金流过滤 |
| `macd_rsi` | 均值回归 | MACD + RSI 超卖/背离确认 |
| `vol_price_breakout` | 量价突破 | 突破近 N 日高点 + 缩量蓄力 + 放量确认 |
| `etf_momentum` | ETF 轮动 | 相对动量 + 绝对动量过滤（仅 ETF） |
| `chan_theory` | 缠论三买三卖 | 日线中枢三买/三卖 + 周线方向确认 + 中枢出场 |
| `fundamental_value` | 质量价值 | ROE/毛利率/PE 历史分位（配置仓 WATCH） |
| `deep_value` | 深度价值 | 低 PB/PE + 股息 + 连续盈利（配置仓 WATCH） |
| `growth_pick` | 成长筛选 | 净利润/净资产增长 + PEG 控估值（配置仓 WATCH） |

## 注意事项

- 本系统仅供学习研究，**不构成投资建议**
- 半自动交易模块生成指令单后需**人工确认**才执行，不会自动下单
- 建议先用历史回测验证策略后再上线
- 数据源以 AKShare 为主，网络异常时自动切换 BaoStock
