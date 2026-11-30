# 盘中实时分析（intraday）设计与口径

> 最后更新：2026-11-30
> 命令入口：`python main.py intraday {status|openvol|sector|realtime|snapshot|boards}`
> 快速上手见 README「盘中实时分析」章节；本文记录设计取舍、字段口径与踩坑，供复核和二次开发。

## 一、定位与边界

- **只读观察层**：`intraday/` 不写 `data/market/**`，不改 `init/update/scan/backtest` 任何既有行为。唯一持久化是 `data/intraday/history.db`（SQLite，已 gitignore）。
- **免鉴权**：全部走腾讯 / 东财公开 HTTP 接口，无 Token、无付费、无 Level-2。腾讯自选股 MCP 依赖 OAuth 且只能在 WorkBuddy 会话内调用，独立 `python main.py` 进程调不到，故直连**同源**公开接口。
- **需要付费的只有**：逐笔成交、十档委托、真实席位/主力标识。本模块未使用，也就不受其限制。东财「主力资金」「封单额」是行情商按委托单金额分档**推算**的，不是交易所披露数据，输出中已标注。
- **时区**：北京时间 UTC+8（无夏令时，不依赖 tzdata）。内部日期统一 `YYYYMMDD`，对外显示 `YYYY-MM-DD`。

## 二、模块地图

| 文件 | 职责 |
|---|---|
| `session.py` | 交易时段/市场状态、`cutoff` 可比截止时刻、交易日历 `trading_days()`、腾讯市场状态串解析 |
| `sources.py` | 统一 HTTP 通道（超时/重试/GBK 解码）、9 个公开接口的封装、代码→`secid`/腾讯代码映射、通道自检 `probe()` |
| `history.py` | SQLite 三表读写与幂等 `INSERT OR REPLACE`、`stats()` |
| `open_volume.py` | 需求①：开盘半小时量能曲线、历史窗口对齐、分位统计、`snapshot()` 落库 |
| `sector.py` | 需求②：板块检索、涨停/炸板池回补、封单率/开盘率多口径、本地日线库回算 |
| `realtime.py` | 需求③：分钟 K 线三级降级、资金流（分时累计 + 日频） |
| `report.py` | Rich 表格渲染 / JSON 输出 / 格式化 |
| `cli.py` | 子命令编排；`main.py` 只做参数注册与转发 |

## 三、命令与参数

| 子命令 | 主要参数 | 说明 |
|---|---|---|
| `status` | `--json` | 6 个通道自检 + A股/港股市场状态 + 快照库统计 |
| `openvol` | `--market {cn,hk,both}` `--days N` `--date YYYY-MM-DD` `--no-snapshot` `--json` | 默认 both，两市场**分别输出** |
| `boards` | `--query 关键词` `--json` | 按名称检索东财板块代码；精确名优先 |
| `sector` | `--board BKxxxx` 或 `--name 名称` `--days N` `--date` `--json` | 封单率/开盘率多口径 |
| `realtime` | `--code` `--market {cn,hk}` `--period {m1,m5,m15,m30,m60,day}` `--bars N` `--daily-flow N` `--no-flow` `--index` `--json` | 指数需显式 `--index` |
| `snapshot` | `--market {cn,hk,both}` `--json` | 落库；**建议 10:05 后每日一次** |

`--json` 是各子命令自己的参数（不是全局参数），输出结构可直接被其他程序消费。

## 四、数据通道清单

| 通道 | 接口 | 用途 |
|---|---|---|
| `tx_quote` | `https://qt.gtimg.cn/q` | 实时快照（现价/今开/昨收/累计成交额/买卖一档） |
| `tx_minute` | `https://web.ifzq.gtimg.cn/appstock/app/minute/query` | 分时**累计**成交量/额、市场状态串 |
| `tx_kline` | `https://ifzq.gtimg.cn/appstock/app/kline/mkline` | 分钟 K 线（降级源） |
| `em_kline` | `https://push2his.eastmoney.com/api/qt/stock/kline/get` | 5/15/… 分钟 K 线历史（主源，需 `ut=fa5fd1943c7b386f172d6893dbfba10b`） |
| `em_clist` | `https://push2.eastmoney.com/api/qt/clist/get` | 板块列表、板块成分股快照（今开/昨收/流通市值/成交额） |
| `em_zt` / `em_zb` | `https://push2ex.eastmoney.com/getTopicZTPool` / `getTopicZBPool` | 涨停池 / 炸板池（需另一枚 pool `ut`） |
| `em_fflow_min` | `https://push2.eastmoney.com/api/qt/stock/fflow/kline/get` | 当日分时资金流累计 |
| `em_fflow_day` | `https://push2his.eastmoney.com/api/qt/stock/fflow/daykline/get` | 近 N 日日频资金流 |
| 本地 | `data/market/cn/stock/*.parquet`、`data/meta/calendar.parquet` | 历史开盘率、交易日历（离线） |

超时/重试由 `config/settings.py` 的 `INTRADAY` 控制：`INTRADAY_TIMEOUT`（默认 8s）、`INTRADAY_RETRY`（默认 2），均可用环境变量覆盖。

## 五、三项指标口径

### 5.1 开盘半小时成交量（需求①）

- **基准**：A股＝`1.000001` 上证综指 ＋ `0.399106` 深证综指；港股＝`100.HSI` 恒生指数。A股是沪深 A 股口径（**不含北交所/ETF/债券**），港股是**恒指成分股口径（非港股全市场）**，两者绝对值**不可横向比较**，只各自与自身历史比分位。
- **窗口**：`09:35 / 09:40 / 09:45 / 09:50 / 09:55 / 10:00` 六根 5 分钟 K 线的**成交额/成交量之和**；集合竞价成交量被数据源计入首根（09:35）。K 线时间戳是**结束时刻**。
- **盘中窗口对齐**（关键）：`session_state()` 给出 `cutoff = min(当前时刻, 10:00)`，`align_bar()` 向下对齐到**已走完**的 K 线。历史每天都截断到与当日**相同根数**，避免拿 09:40 的两根去比完整半小时。09:30~09:34 没有一根走完时，直接拒绝出放量结论。
- **统计**：近 N 个交易日的均值/中位/分位/偏离均值；分位为当日值在历史序列中的百分位排名。回放 `--date` 时按完整 10:00 窗口计算，不受当前时刻影响。
- **历史来源**：东财分钟 K 线（约 31 个交易日）＋ SQLite 累积曲线合并；日期格式在合并处统一，避免 `2026-11-27` 与 `20261127` 被当成两天。

### 5.2 板块封单率 / 开盘率（需求②）

「封单率」「开盘率」没有唯一定义，因此**全部输出并分别标注**：

| 指标 | 计算 |
|---|---|
| 封单率 | 板块内涨停股 `fund`（封单额）之和 ÷ 流通市值之和 |
| 封成比 | 封单额之和 ÷ 成交额之和 |
| 封板率 | 封住数 ÷ (封住数 + 炸板数) |
| 开盘率/高开率 | `今开 > 昨收` 的成分股占比 |
| 高开≥2% 占比 | `(今开/昨收 − 1) ≥ 2%` 的占比 |
| 平均开盘涨幅 | 各成分股 `(今开/昨收 − 1)` 的算术均值 |
| 涨停/炸板家数 | 板块成分股与涨停池/炸板池的交集 |

- **开盘率当日与历史统一走本地日线库** `open/preclose`（同源同算法），不混用实时快照。
- **盘中回退规则**（本地库当日日线收盘后才更新）：当日无日线时，「当日」回退到**最近收盘日**做同口径比对，输出标明「最近交易日回放（非实时）」；实时 `clist` 快照的高开率**单列参考、不参与分位**。
- **封单历史**：涨停池按日回补并缓存；盘中涨停池是**时点值**，不能与全天收盘历史直接比分位。
- 开盘初期成交额分母极小，**封成比会异常放大**，不宜跨期比较。小板块涨停样本不足时输出会提示「分位不可靠」。

### 5.3 实时 K 线与资金流（需求③）

- K 线三级降级：东财 `kline/get`（含港股 secid 重试）→ 腾讯 `mkline` → 腾讯分时累计值差分（**近似 OHLC，明确标记 `approx`，不可用于精确形态判断**）。
- 资金流：当日分时累计 + 近 N 日日频（主力/超大单/大单净额与占比），东财推算口径。
- 指数与个股代码会重叠（`000001` 既是上证综指也是平安银行），必须由 `--index` 显式指定，不允许静默猜测。
- 最后一根 K 线在收盘前是**未完成**状态，输出会提示数值持续变动。

## 六、本地存储

`data/intraday/history.db`（标准库 `sqlite3`，无新增依赖；已加入 `.gitignore`）：

| 表 | 主键 | 内容 |
|---|---|---|
| `open_volume` | `(trade_date, market, secid, minute_offset)` | 每日开盘半小时**逐根累计**曲线，长期累积突破接口 1488 根上限 |
| `zt_daily` | `(trade_date, code, status)` | 涨停/炸板池按日缓存；字段含 `fund/ltsz/amount/zbc/fbt/lbt` |
| `sector_daily` | `(trade_date, board, metric)` | 板块指标日频值 |

保证：
- `load_zt()` 返回 `None` 表示「未缓存」、返回 `[]` 表示「确实零涨停」——两者必须区分。
- **空池不落库**，避免把盘前空数据当成历史事实。
- `INSERT OR REPLACE` 幂等，重复跑 `snapshot` 不产生重复行。
- `snapshot()` 在 10:00 前**拒绝写入当日**，防止把进行中的 1 根 K 线误存成完整半小时、污染历史基线。

## 七、踩坑与已知局限

1. **分钟线上限**：东财 `klt=5` 约 1488 根（A股 ≈31 日 / 港股 ≈22 日），`beg` 参数也无法突破；历史只能靠每日 `snapshot` 累积。
2. **涨停池 `qdate` 是查询日不是数据日**，已忽略，统一以请求的 `date` 为准。
3. **盘前 `clist` 的「今开」会在上一日快照与今日竞价价之间切换**，与封单池数据日期不一致；这正是开盘率改走本地库的原因。
4. **本地库各标的截止日不一致**，输出会显示「有效样本 N/M」；若滞后需先跑 `python main.py update`。
5. **板块成分是当前成分**，历史回看存在幸存者偏差。
6. **港股无涨跌停**，封单类指标不适用；港股快照时间戳可能滞后于 A 股。
7. **源间分歧不静默取一**：实测涨停家数东财涨停池与腾讯自选股 MCP `CNT_REACH_UPLIMIT` 存在数只差异（口径不同），输出保留各自来源，分歧时以交易所/官方公告为准。
8. **放量 ≠ 上涨**：量能分位是相对自身历史的统计量，不含方向信息，需配合指数涨跌幅、板块承接等另行判断，不做消息面归因。
9. `trading_days()` 优先读 `data/meta/calendar.parquet`，缺失时退化为工作日；默认裁到今天之前，避免把日历里的未来交易日当历史。

## 八、验证方法

- **通道自检**：`python main.py intraday status`（6 个通道全 OK 才算可用）。
- **异常值双源交叉验证**：遇到极端分位（如 100% 分位）时，用腾讯 `qt.gtimg.cn` 快照的累计成交额与东财 5 分钟 K 线逐根累加对账；两者应只差当前未走完 K 线的部分。2026-11-30 实测：东财 6 根累加 8,017.94 亿，腾讯 10:04 快照 8,570.55 亿，加 10:05 进行中那根 557.74 亿 = 8,575.68 亿，差 5 亿属时间戳差异。
- **回归**：`python -m compileall -q intraday main.py config/settings.py`；`pytest tests/test_data_quality.py tests/test_store.py`（36 passed，实测于 2026-11-30）。
- **三种场景冒烟**：盘前（回放）、盘中（窗口对齐）、历史回放（`--date`），加 `--json` 检查结构完整性。

## 九、尚未接入（可选后续）

- `snapshot` 未挂进 `main.py schedule` 自动调度，目前需手动或外部 cron/任务计划每天 10:05 跑一次。
- `openvol` 只有市场级指数口径，暂不支持 `--codes` 自定义股票池。
- `sector` 未把某个口径设为主指标，当前是全口径平铺输出。

> **免责声明**：本模块为公开数据的量化统计工具，仅供学习研究，不构成投资建议。市场有风险，投资需谨慎。
