# Alpha量化 — 数据层文档

> 数据层接口、各域结构、数据源说明、待办缺口。
> 最后更新：2026-11-30（数据源表新增 `intraday` 免鉴权公开行情通道；分钟K线待办区分「盘中只读已实现」与「历史分钟线入库未实现」；详见 `docs/intraday.md`）
> 2026-11-19（每日更新可靠性：Tushare HTTP 非 2xx 静默空表防护（`call_nonempty` 重试/报错）；目标交易日启动快照 `TARGET_TRADE_DATE`（16:00 前只更新上一交易日，整轮不中途切换）；`update_daily.sh` flock 等待、预检与收尾覆盖率校验；`repair-kline` 强制覆盖修复异常 K 线）
> 2026-11-11（ETF `fund_adj` 后复权 + `repair-etf-adj`；港股指数 HSI/HSCEI/HSTECH 接入；主要宽基指数 PE/PB 回填；Tushare 资金流无权限时 AKShare/东财 fallback）
> 2026-10-10（moneyflow `stock`/`margin` 每日增量改按 `trade_date` 批量一次取全市场，请求数 ~1.1 万→每交易日 2 次；events E2 全市场改按日期批量（减持按月/回购按周/质押逐日探测 `end_date`/分红按交易日），~2.2 万次→百余次、约 1.5h→1~2min，逐只 `--codes` 保留；港股资金流加最小间隔限速+连续失败熔断+失败穿透 `_check_bulk_result`；`update_daily.sh` 港股跳过窗口改为仅盘中 09:30–16:15、跳过计入汇总并以退出码 1 结束）
> 2026-09-29（events E2 新增回购 `buyback`（Tushare `repurchase`）；moneyflow 域资金主体数据 `top_inst`/`block_trade`/`hk_hold`）
> 2026-09-28（moneyflow 域新增资金主体数据 `top_inst` 龙虎榜席位明细 / `block_trade` 大宗交易 / `hk_hold` 北向个股持股；下载器 `init_top_inst`/`init_block_trade`/`update_hk_hold`）
> 2026-09-23（港股数据批次1：资金流 `update-hk-moneyflow`、财务 5 表 `update-hk-financials`、分红事件 `update-hk-events`、PCF 估值；store_moneyflow/store_fundamental 增加 market 维度；A股 pcf_ttm 补充 `update-cn-pcf`）
>
> 2026-09-22（macro 域修复：`update_db()` 补齐汇率/境外指标 + 新增 `update-macro` CLI；换源 CPI/PPI→东财、社融→Tushare `sf_month`、汇率→外管局中间价、DXY→东财 100.UDI 直连、WTI→新浪外盘 CL，修复 oil_wti 误存黄金数据；补齐 `copper_lme`（新浪 CAD，LME 铜）与 `fed_rate`（东财数据中心利率目标），macro 14 项全部落地。）
>
> 2026-08-13（新增港股 `init-hk / update-hk` 下载器 `data/downloader_hk.py`，优先支持港股通标的；Tushare `hk_daily` 账号限频 1次/小时 → 主用 AKShare Sina 源。）
>
> 2026-06-21 补充：新增 store_meta.map_to_l1 接口；记录 ETF 估值 Tushare 权限缺口（sw_daily/fund_portfolio）与过渡方案；新增 data/etf_config.json 说明。
>
> **项目基础信息见 `docs/project.md`**
> **数据需求详细定义（D1~D7 含需求来源、字段要求、时效要求）见 `docs/requirements.md` 第二章**

---

## 一、当前数据库状态

```
data/market/cn/                       ← 主数据（Tushare hfq 口径，2026-06-17 全量重建）
  stock/        5531只   318万行   289MB   字段：OHLCV+换手率+PE/PB/PS+isST
  index/         760只    38万行    32MB   字段：OHLCV+pct_chg
  etf/          2032只    93万行    57MB   字段：OHLCV+pct_chg+adj_factor（后复权 hfq）
  ipo_dates.json         8957只上市日期+行业+名称索引

data/market/hk/                        ← 港股（2026-08 新增，AKShare Sina 源，后复权 hfq）
  stock/        N只                 字段：OHLCV+preclose+pct_chg（volume=股/amount=元HKD）
  ipo_dates.json（hk:* 键）         含 hk_connect 标志（是否港股通标的）

data/market_baostock/cn/              ← BaoStock 历史基线（静态快照，交叉验证用，不再更新）
  stock/        5208只   baostock hfq 口径（2026-06-16 备份）

data/fundamental/
  profit/       5207只   季频盈利数据（2024Q1起）
  balance/      4819只   季频资产负债
  cashflow/     5207只   季频现金流
  growth/       5207只   季频成长能力
  dupont/       5207只   季频杜邦分析
  hk/                    港股财务（东财：三大报表 + 成长/杜邦指标，按 code 分片）

data/meta/
  industry_classify.parquet  申万分类树（L1=31 / L2=134 / L3=346，SW2021，Tushare）
  industry_member.parquet    股票→三级行业映射（5530只，Tushare index_member_all）
  industry_csrc.parquet      证监会行业分类
  industry_sw.parquet        申万行业分类（旧版，向后兼容）
  sw_index/                  申万行业指数日线
  calendar.parquet           交易日历

data/factor/
  （计算型因子域，台阶二前暂空。）

data/macro/
  国内宏观（D5a）：
  bond_yield.parquet     中外国债收益率2Y/5Y/10Y/30Y（含美债字段，日频）
  cny_usd.parquet        人民币汇率CNY/USD（日频）
  m2.parquet             M2货币供应同比（月频）
  shrongji.parquet       社融规模增量/存量同比（月频）
  cpi_ppi.parquet        CPI/PPI同比（月频）
  pmi.parquet            PMI制造业/非制造业（月频）
  境外宏观（D5b）：
  fed_rate.parquet       美联储基金利率目标（上限/下限，事件触发）
  us_bond_yield.parquet  美债收益率2Y/5Y/10Y/30Y（派生自 bond_yield，日频）
  vix.parquet            VIX恐慌指数（VIX期货代理，日频）
  dxy.parquet            美元指数DXY（日频）
  oil_wti.parquet        WTI原油价格（日频）
  copper_lme.parquet     LME铜价（新浪 CAD，美元/吨，日频）
  sp500.parquet          标普500指数（日频）
  hsi.parquet            恒生指数（日频）

data/moneyflow/
  stock/                 个股资金流（Tushare，2010起，按code分片）
  industry/              行业资金流（东财 BK 体系，按date分片，583个交易日）
  market.parquet         大盘资金流（Tushare 东财，单文件）
  northbound.parquet     北向资金（AKShare，日频，2024起）
  margin/                融资融券明细（Tushare，按code分片）
  top_list/              龙虎榜汇总（Tushare，按date分片）
  top_inst/              龙虎榜席位明细（Tushare top_inst，按date分片；资金主体识别）
  block_trade/           大宗交易（Tushare block_trade，按date分片；大宗买方）
  hk_hold/               北向个股持股（Tushare hk_hold，按code分片；普通积分账户季度披露）
  hk/stock/              港股个股资金流（东财，主力/超大/大/中/小单净额+占比，滚动约100个交易日）

data/events/
  calendar.json          E1 定期事件日历
  corporate/             E2 企业事件（按code分片）
  market_shock/          E3 突发事件归档

data/etf_config.json     ← ETF 元数据与政策配置（手工维护，可进 git）
                            名称/跟踪指数/sw_l2_codes映射/政策展望/标签，供 etf_agent 三维评分

data/fund/               ← 基金/ETF 数据（Phase 2）
  basic.parquet            ETF 列表（Tushare fund_basic market=E）
  share/                   基金份额（fund_share，按代码，日频）
  nav/                     基金净值（fund_nav，按代码，日频）
  index_weight/            指数成分权重（index_weight，按月，按指数）
  etf_index_map.json       ETF→跟踪指数映射（派生 + 人工可覆盖）

data/smart_money/        ← 资金主体/席位字典（生成物多已 gitignore）
  seat_aliases.json        席位别名字典（手工维护，可进 git）
  seat_labels.json         席位硬标签（由 xlsx 导入，gitignore，可重建）
  seat_dictionary.json     席位字典主表（硬标签+软标签，gitignore，可重建）
  seat_dictionary.csv      席位字典 CSV（gitignore）
  seat_dictionary_report.md 构建报告（gitignore）
  seats.json               席位累计画像档案（gitignore）
```

**行业资金流双体系说明：**
- `data/meta/industry_classify` + `industry_member`：申万 SW2021（L1/L2/L3），用于行业归属查询
- `data/moneyflow/industry`：东财 BK 板块资金流（1013个），名称覆盖申万L1全部31个、L2约95%（127/134）、L3约97%（334/346）
- 缺资金流的申万 L2（7个）：国有大型银行Ⅱ/股份制银行Ⅱ/城商行Ⅱ/农商行Ⅱ/其他银行Ⅱ/本地生活服务Ⅱ/社交Ⅱ（东财将银行合并为单一板块）

---

## 二、存储接口

所有 store 模块遵循统一接口风格，Parquet + snappy 压缩。

### 2.1 market 域（data/store.py）

```python
import data.store as store

# 读写
store.save(code, df, asset_type="stock", market="cn") -> None
store.load(code, asset_type="stock", market="cn",
           start=None, end=None) -> Optional[DataFrame]
store.exists(code, asset_type="stock", market="cn") -> bool
store.last_date(code, asset_type="stock", market="cn") -> Optional[str]
store.list_codes(asset_type="stock", market="cn") -> List[str]
store.stats() -> dict  # {"cn": {"stock": {"count", "rows", "size_mb"}, ...}, "total": {...}}

# 上市日期（key 格式 "cn:600519"）
store.load_ipo_dates() -> Dict[str, dict]
store.save_ipo_dates(ipo: Dict[str, dict]) -> None
store.get_ipo_date(code, market="cn") -> Optional[str]
store.trading_days_since_ipo(code, market="cn", as_of=None) -> Optional[int]
```

A股字段：`open, high, low, close, preclose, volume, amount, turn, trade_status, pct_chg, pe_ttm, pb_mrq, ps_ttm, pcf_ttm, is_st, dv_ratio, dv_ttm, total_mv, circ_mv`

- 2026-12-20 新增（来源 Tushare `daily_basic`）：`dv_ratio` / `dv_ttm`（股息率，单位 %）、`total_mv` / `circ_mv`（总市值 / 流通市值，单位：万元，Tushare 原始口径）。
  此前 `deep_value` 策略读取 `dv_ratio` 但 K 线中没有该列，股息率过滤从未生效；市值是因子中性化的前提。
  存量数据用 `python main.py backfill-valuation` 回填（只补空值，不覆盖已有数据；重复执行安全）。

**停牌行情不保留行（2026-12-22 清理，硬规则）**

- A 股个股文件只保留**有成交的交易日**：停牌日整行缺失，不得保留 `trade_status="0"` 的占位行。
  2026-06-16 前的 BaoStock 存量曾遗留 4610 行（762 只，2024-01-02~2026-06-03）：
  价格为旧值、成交量为空、`pct_chg` 为空，而**次日 `pct_chg` 按真实前收计算**，
  导致 `close` 环比与 `pct_chg` 不一致，污染 `rev_1` / `mom_20` / `vol_20` 等因子。
- `trade_status` 列保留，但正常情况下全为 `"1"`；`is_st` 同理仅表达历史标记。
- 存量清理：`python -m tools.clean_price_chain --apply`（先导出被删行 CSV 与原始文件备份，再删除并复检）。
  检查函数在 `data/quality.py`：`find_suspension_rows` / `drop_suspension_rows`。
- `research/panel.load_panel` 仍会对 `close/high/low` 做 `ffill`（矩阵对齐与停牌期持仓收益需要），
  **但因子评估与选股以成交额 `amount >= 门槛` 掩码剔除停牌日**；停牌残留行会绕过这个掩码
  （`amount` 为 NaN 经 `fillna(0)` 实际被掩码，但价格污染会传给下一天的真实交易行），因此必须在源头上删除。

**复权链一致性校验（2026-12-22 新增）**

- 不变式（后复权序列）：`(close[t] / close[t-1] - 1) × 100 ≈ pct_chg[t]`，允许 0.5pp 容差。
  不成立即说明 `close` 与 `pct_chg` 不在同一复权口径（因子断链）。检测：`data.quality.find_broken_chain(df)`。
- 清理残留行后仍存在断链时，对断链股票用 Tushare `pro_bar(adj='hfq')` 自 2024-01-02 **全量重抓并整表替换**：
  `python main.py repair-chain`（默认自动找出断链股票，`--codes` 指定，`--dry-run` 只列清单）。
  2026-12-22 首次清理：断链 264 行、245 只，其中 196 行为 2026-11-24 北交所 920 系列复权口径变更，
  其余为除权后历史价未随新因子缩放。`refetch_full` 整表替换前会保留本地已有的 `is_st="1"` 标记
  （Tushare 接口不回传历史 ST，下载器恒置 "0"）。
- 单日涨跌幅异常校验按板块分档，不用统一的 ±11%：`data.quality.price_limit_pct(code, is_st)` —
  主板 10%、创业板/科创板 20%、北交所 30%、主板 ST 5%，另加 0.5pp 容差。
  新股上市首日、复牌首日等无涨跌幅限制的交易日仍会被标记，需要人工溯源（不自动删除）。

**复权口径统一（2026-12-22，硬规则）**

底层研究库（行情、因子、回测、因子评估）**统一用后复权（hfq）**：后复权历史价不随新的分红/折算变动，
已跑的回测与因子值可复现；前复权基准每天变，不作为存储口径。

| 市场/资产 | 存储口径 | 公式 | 复权字段 | 原始价反算（执行层） |
|---|---|---|---|---|
| A 股个股 | 后复权 hfq | `hfq = raw × adj_factor`（Tushare `pro_bar(adj='hfq')`） | `adj_factor` | `raw = close / adj_factor` |
| A 股 ETF | 后复权 hfq | `hfq = raw × adj_factor`（Tushare `fund_adj`） | `adj_factor` | `raw = close / adj_factor` |
| 港股个股 | 后复权 hfq | `hfq = raw × adj_factor + adj_cash`（新浪港股，加法模型） | `adj_factor`、`adj_cash` | `raw = (close − adj_cash) / adj_factor` |
| 指数 | 不复权 | — | 无 | 原值 |

- `volume`、`amount`、`turn`、换手率、估值列不随复权调整；`pct_chg` 与后复权 `close` 同口径
  （`(close[t]/close[t-1]-1)×100`，除权除息日反映总回报），`preclose = close[t-1]`。
- A 股个股 `adj_factor`（Tushare，按交易日批量回填：`python main.py backfill-adj-factor`；每日更新自动补当日）。
- ETF 存量历史曾按「`price × factor / latest`」存成前复权（最新价保持原始价），2026-12-22 一次性迁移为
  `price × factor`（`python main.py repair-etf-adj --from-qfq`），迁移后最新价 = 原始价 × 最新因子。
  增量更新直接取 `price × factor`，不再随最新因子缩放历史。
  迁移带防呆（避免重复缩放）：已迁移代码记入 `data/meta/etf_hfq_migration.json`，重跑直接跳过；
  不在标记内的文件先用 Tushare `fund_daily` 原始价核对 `close/adj_factor`——一致判已后复权跳过、
  不一致才迁移、取不到原始价则不缩放（计入 `unknown`，确认是旧文件后用 `--codes X --force` 单独处理）；
  `--force` 仅在明确知道文件仍是前复权时使用。
- 港股复权取 AKShare 新浪 `stock_hk_hist_sina(adjust='hfq-factor')`，按「不晚于交易日的最近一条记录」
  对齐（除权日非交易日也要前向填充）。Tushare `hk_daily_adj` 当前账号无权限，因此**新浪抓取失败时
  不再回落不复权的 Tushare `hk_daily`**（会把原始价写进复权序列造成断链），按失败处理、下次重试。
  已知数据源瑕疵：新浪港股 `raw` 与 `hfq` 在 2014-05~2015-05 有 237 行约 0.2% 不一致（腾讯等历史价
  取整口径问题），2020 年以来逐行一致。港股 `preclose`/`pct_chg` 由**全历史**后复权 `close` 计算后再切片，
  避免增量每次只取单日导致首行 `preclose`/`pct_chg` 为空。
- **执行层单独换算**：扫描/信号输出、推送、指令单、持仓/出场价位展示一律用原始价（现价）；
  研究、策略计算、回测、因子仍用后复权。统一入口 `data/price_adjust.py`：
  `raw_scale(code, date, asset_type, market)`、`convert_signals_to_raw(signals, date)`。
  转换范围：`Signal.price`、`extra.exit_levels`（stop_loss/take_profit/atr/support/resistance/scale_levels）、
  `extra.key_levels`、`extra.analysis` 的 `price_low_20d`/`price_high_20d`；比例一致（同一缩放因子）。
  数据缺复权因子时返回 1.0（视为原值）并告警，不抛错。`TradeAssistant` 接收到的信号价即原始价。
- **研究面板缓存带复权口径标记**：`research/panel.py` 的缓存 meta 记录 `adj` 口径标记（`PRICE_BASIS`，
  当前 `hfq:v1`）。旧缓存无该字段、或口径版本变更（递增 `PRICE_BASIS`）时缓存自动失效重建，
  避免「数据已迁口径、缓存仍给旧价」的静默错位（2026-12-22 ETF 迁移后即出现此情况，已删旧 ETF 缓存）。
  以后复权方式/价格单位等口径变更，改 `PRICE_BASIS` 版本号即可让所有面板缓存自动失效。

**每日预检（只告警、不自动删，2026-12-22 接入）**

`python -m tools.price_chain_precheck` 在每日更新收尾校验后运行：检查 A 股个股/ETF/港股的复权断链
（`find_broken_chain`）以及 A 股个股涨跌幅超板块上限（`check_price_anomaly`），只输出告警与修复命令，
**不修改任何数据、不改变退出码**。新股首日、复牌首日、北交所/N 股等无涨跌幅限制或特殊情形会被标记，
需人工溯源，禁止自动删除。

指数/ETF字段：`open, high, low, close, preclose, volume, amount, pct_chg`；ETF 另有 `adj_factor`

港股字段（`market="hk"`）：`open, high, low, close, preclose, volume, amount, pct_chg, pe_ttm, pb_mrq, pcf_ttm, adj_factor, adj_cash`
- `volume` 单位股、`amount` 单位 HKD 元，直接存储（Tushare hk_daily / AKShare 均为该口径，勿照搬 A 股 ×100/×1000 换算）
- 后复权（新浪加法模型 `close = raw × adj_factor + adj_cash`，见上表）；港股通资格存于 ipo_dates 的 `hk_connect` 标志（`store.get_ipo_date` 同级可读）
- `pe_ttm` / `pb_mrq` / `pcf_ttm`：由 `update-hk-valuation` 从百度股市通抓取后合并进 K 线文件（行情列不被覆盖）；日频、近三年历史（市销率 PS 百度不提供，待批次 2）

注意：`trading_days_since_ipo` 当前用自然日计算，命名有误导性，待修复。

### 2.2 meta 域（data/store_meta.py）

```python
import data.store_meta as store_meta

store_meta.save(data_type, df, code=None) -> None
store_meta.load(data_type, code=None, start=None, end=None) -> Optional[DataFrame]
store_meta.exists(data_type, code=None) -> bool
store_meta.last_date(data_type) -> Optional[str]
store_meta.get_member_stocks(industry_codes, level="L1") -> list[str]
store_meta.get_stock_l1_industry(code) -> Optional[str]
store_meta.get_industry_etfs(industry_codes, available_codes=None) -> list[str]
store_meta.map_to_l1(industry_codes, level="L2") -> list[str]
# get_member_stocks：行业代码 → 成员股列表（正向）
# get_stock_l1_industry：股票代码 → 申万L1行业代码（反向，带模块级缓存；deep_value 金融/地产排除用）
# get_industry_etfs：根据申万L1行业代码列表，返回对应代表性行业ETF代码列表
# SW_L1_ETF_MAP：模块级常量，31个申万L1行业→代表性行业ETF映射表（供L2输出etf_candidates用）
# map_to_l1：沿 industry_classify.parent_code 链将 L2/L3 行业代码上溯到 L1 父级
#            （ETF白名单 SW_L1_ETF_MAP 按 L1 键，L2/L3 行业池需先桥接）
```

`data_type` 取值：`industry_csrc` / `industry_sw` / `sw_index` / `calendar`
              / `industry_classify`（申万三级分类树）/ `industry_member`（股票→三级行业映射）

**申万三级行业分类（2026-06 新增，Tushare SW2021 体系，代码匹配）：**

- `industry_classify`：申万分类层级树（单文件），列 `index_code`（如 801016.SI）/ `industry_name` / `level`（L1/L2/L3）/ `industry_code` / `parent_code`。L1=31、L2=134、L3=346。
- `industry_member`：股票→三级行业映射（单文件，来自 Tushare `index_member_all`），列 `l1_code/l1_name/l2_code/l2_name/l3_code/l3_name/ts_code/name/in_date/out_date/is_new`，一只股票一行直接含三级归属。

> **设计要点**：放弃 AKShare 名称匹配方案，全部用 Tushare 申万代码体系（`index_classify`/`index_member_all`），层级关系靠 `parent_code`，行业归属靠 `l1/l2/l3_code`，无名称匹配的脆弱性。
> 原 `industry_sw`（AKShare 一级映射）保留不删，向后兼容；scanner 行业过滤优先用 `industry_member`，回退 `industry_sw`。


### 2.3 fundamental 域（data/store_fundamental.py）

```python
import data.store_fundamental as store_fund

store_fund.save(code, df, data_type, market="cn") -> None
store_fund.load(code, data_type, start=None, end=None, market="cn") -> Optional[DataFrame]
store_fund.load_asof(code, data_type, as_of=None, history=None, market="cn") -> Optional[DataFrame]
store_fund.exists(code, data_type, market="cn") -> bool
store_fund.last_date(code, data_type, market="cn") -> Optional[str]
```

`load_asof` 为 point-in-time 接口：只返回 `pubDate <= as_of` 的财报；
缺 `pubDate` 时按报告期 +90 天保守估算可见日。`history` 指定返回最近 N 期
（TTM 计算需 `history>=8`），不传则只返回最新一期。`as_of=None` 等价于最新快照。

`data_type` 取值：`profit` / `balance` / `cashflow` / `growth` / `dupont`
`market` 取值：`cn`（默认，`data/fundamental/{type}/`）/ `hk`（`data/fundamental/hk/{type}/`，来源东财：三表 + 主要指标拆分）

#### 新鲜度判定（按应披露报告期，不按距今天数）

财务数据是季频，不能用「最新日期距今几天」判断是否过期——三季报的报告期固定是 9 月 30 日，
正常与停更按天数看都是红叉。统一改用「当前应已披露的报告期」：

```python
store_fund.expected_report_period(as_of=None) -> str          # 'YYYY-MM-DD'
store_fund.freshness(data_types=None, sample=300, as_of=None) -> dict
#   {'balance': {'expected': '2026-09-30', 'latest': '2026-03-31',
#                'ok': 12, 'total': 300, 'coverage': 0.04, 'stale': True}, ...}
store_fund.stale_types(as_of=None, min_coverage=0.9) -> list[str]
```

- **应披露报告期**：取最近一个披露截止日已过的报告期。一季报与年报截止 4/30，半年报截止 8/31，
  三季报截止 10/31。例：11/1 ~ 12/31 期望三季报（当年 9/30）；1/1 ~ 4/30 仍期望上年三季报
  （当年年报与一季报尚未截止）；5/1 ~ 8/31 期望一季报（3/31）；9/1 ~ 10/31 期望半年报（6/30）。
- **达标**：抽样股票中 `last_date >= 期望报告期` 的比例 ≥ 90%（容忍停牌、退市等少数未披露的公司）。
  某类一只股票都没有时同样判为过期。
- `data-status` 命令、`agent_tools.check_data_freshness`、扫描器与每日更新脚本的收尾校验
  共用这一判定。扫描器对财务过期**只记日志、不中止扫描**。
- 披露截止日当天及之前不要求新报告期，因此不会在披露期内误报。

#### 更新规则与数据来源限制

- `update_db()` 的更新范围是**从应披露报告期到当前季度**的全部季度。此前只取最近两个季度：
  1 月份运行时窗口是四季度和次年一季度，而四季报尚未披露，漏掉的三季报就永远补不回来。
- 唯一数据来源是 BaoStock，**没有备用源**。BaoStock 登录需要连接 `www.baostock.com:10030`，
  该端口不可达时登录会长时间挂起；下载器在登录失败时会立即报错中止，不再逐只股票等待超时。
- **接口返回空必须告警，不能记成「跳过」**（2026-11-10 的教训：资产负债类一只都没取到三季报、
  利润类只取到 518 只，当次运行却显示「完成」）。BaoStock 返回错误码时同样计入当次汇总的
  「接口报错」数并输出告警。每类下载结束后区分三种计数：
  - `跳过`：本地已有该范围的数据，本次无需抓取；
  - `失败`：请求过程中抛出异常；
  - `空`：请求成功但整个更新窗口内一行数据都没返回。
  `空 > 0` 时输出告警；进度与完成行同时显示 `空` 的数量。
- **更新结束后按新鲜度复检**：`update_db()` 在五类都尝试过之后调用 `freshness()`，
  仍有未达标的类型时输出每类的达标比例，并抛出 `RuntimeError`。
  这样每季度脚本会把该步骤记为失败（退出码 1），而不是在数据缺失时显示成功。
  五类都会先尝试完，不会因为第一类不达标就跳过后面的类型。
- 该库由 `scripts/update_quarterly.sh` 更新（手工或双击 `scripts/run_update_quarterly.bat`），
  也可以在每日更新中自动补齐（见下）。每日更新的收尾校验负责发现停更。
- **BaoStock 会话会在批量请求中途失效**（2026-12-20 实测：利润类写入 2281 只后，其余 2942 只
  连续取不到数据，全部是深市股票，而 9 月 22 日同一批股票正常写入；随后重新登录的资产负债类
  又正常写入）。失效后接口不抛异常，只返回空或错误码。对应的处理规则：
  1. **连续取空触发重连**：连续 `EMPTY_STREAK_RELOGIN`（20）只股票在更新窗口内没有取到任何数据时，
     退出登录、暂停后重新登录，再继续；失效的会话不会一直用到这一类结束。
  2. **补抓一轮**：一轮结束后，对没有取到数据的股票在重新登录后再抓一次；仍未取到的才计入 `空`。
  3. **增量更新**：`update_db(..., incremental=True)` 时，本地最新报告期已达到应披露报告期的股票
     不再请求。每日更新使用这种方式，正常情况下没有缺口，几秒内跳过全部股票。
  4. **告警可见**：下载器的告警同时输出到标准输出。季度脚本通过 `python -c` 调用，没有配置日志，
     只写日志的话告警不会出现在 `update_quarterly.log` 里。
- **每日更新自动补齐**：`scripts/update_daily.sh` 在收尾校验之前检查五类是否达到应披露报告期，
  有未达标的类型时调用增量更新，只补这些类型。该步骤失败不中断每日更新的后续步骤，
  并记入失败汇总。
- **在 WorkBuddy 会话的沙箱内不能判断 BaoStock 是否可达**（2026-12-20 实测后更正）：
  沙箱只放行 80/443 端口，在沙箱内连接 10030 必然超时，这不代表本机网络有问题。
  沙箱外的每日更新任务在同一日期登录 BaoStock 成功。排查该端口必须在沙箱外进行。

### 2.4 factor 域（data/store_factor.py）

> 台阶二重构：factor 域重新定位为**计算型因子**（动量/价值/质量等衍生值）。
> 原始资金流（个股/行业/大盘/北向）已迁往 moneyflow 域（见 2.6）。

```python
import data.store_factor as store_factor

store_factor.save(factor_name, df, code=None) -> None
store_factor.replace(factor_name, df, code=None) -> None      # 整表覆盖（全量重算）
store_factor.load(factor_name, code=None, start=None, end=None, codes=None) -> Optional[DataFrame]
store_factor.exists(factor_name, code=None) -> bool
store_factor.last_date(factor_name, code=None) -> Optional[str]
```

`factor_name` 任意因子名。**两种存储形态，由是否传 `code` 决定**（2026-12-20 契约修订）：

| 形态 | 触发条件 | 文件 | index | columns | 增量语义 |
|---|---|---|---|---|---|
| **横截面宽表**（因子层标准形态） | `code=None` | `{factor_name}.parquet` | `DatetimeIndex`（交易日） | 6 位代码 | **按 `(date, code)` 单元格 upsert** |
| 单标的时序 | `code="600519"` | `{factor_name}/{code}.parquet` | `DatetimeIndex` | 任意 | 按日期整行覆盖 |

**宽表契约（`FactorFrame`）**

1. `index` 必须是 `DatetimeIndex`（或含 `date` 列，自动设为索引）；**禁止 MultiIndex** —— `(date, code)` 长表会被明确拒绝并
   抛 `TypeError`，调用方须先 `pivot` 成宽表。历史上 `_normalize` 会静默强转，导致长表报出难以理解的错误，现改为显式契约。
2. `NaN` 表示「该日该标的不可得」（停牌、未上市、未披露），**不填 0**。
3. `save()` 合并规则：新值覆盖同单元格旧值，新值缺列/缺日时保留旧值。**禁止按日期整行覆盖** —— 实测整行覆盖会把本次
   批次未包含的标的静默抹成 NaN（「有数据、无内容」）。需要清空旧值时用 `replace()`。
4. 宽表与单标的时序不可混用同一 `factor_name`。

> 修订背景：`c8318aa`（2026-06-16 P3 数据域重构）把原资金流存储改名为 factor 域时只改了参数名和文档，
> 存储逻辑仍是「单标的时序」假设；本次按因子层实际需要（分位数/中性化/IC 均需「某日 × 全部标的」矩阵）修订契约。

**因子引擎（2026-12-20 落地）**

- 因子定义：`data/factor_spec.py` 的 `FactorSpec(name, category, func, lookback, description)` 与注册表 `FACTOR_SPECS`。
  `func(panel) -> DataFrame`（日期 × 代码宽表），只允许使用 `research.panel` 的字段，**只依赖当日及之前的数据**。
- 计算：`data/downloader_factor.FactorDownloader`（名字沿用域框架，实际是「计算器」）。
  `init_db(start)` 全量计算后 `replace()`；`update_db()` 全量重算后把**最新已存日期之后**的行按单元格 upsert 进去。
  因子在日期 t 的值只取决于 ≤ t 的数据，所以已存行不会变化，增量是安全的。
- 依赖：`downloader_factor → research.panel`（唯一加载基座）`+ store_factor`。新增因子只需在注册表加一项，
  `init-factor` / `update-all` 第 5 步 / Agent 工具的 factor 分支自动生效。
- 上线门槛：每个因子必须先通过 `research/factor_eval.py`（见 `research/README.md`），评估结果见 `research/factor_report.py`。

首批因子（全部日线可算，不需要 Level-2）：

| 名称 | 类别 | 定义 | `lookback` |
|---|---|---|---|
| `mom_20` / `mom_60` / `mom_120` | 动量 | `close / close.shift(n) - 1` | 121 |
| `rev_1` / `rev_5` | 反转 | `close.shift(n) / close - 1`（越大表示近期跌幅越大） | 6 |
| `vol_20` / `vol_60` | 波动率 | 日对数收益的 n 日滚动标准差 | 61 |
| `turn_mean_20` | 换手率 | 换手率 20 日均值 | 20 |
| `turn_ratio_5_60` | 换手率变化 | `turn.rolling(5).mean() / turn.rolling(60).mean() - 1` | 60 |
| `amihud_20` | 价格冲击 | `mean(|日收益| / 成交额) × 1e9`（Amihud 非流动性） | 20；成交额为 0 的日子不计入 |

> 覆盖率如实在 `research/factor_report.py` 中报告（各因子每日非空比例），不设硬门槛。
> 基本面因子（EP/BP/ROE/应计利润等）须走 point-in-time 财务矩阵，待 `research/fundamental.py` 扩充字段后加入同一注册表。

### 2.5 macro 域（data/store_macro.py）

**2026-12-20 新增三类数据**（补「信用利差」「政策利率」缺口；接口限频/权限实测见下）：

| `data_type` | 来源 | 字段（单位：%） | 说明 |
|---|---|---|---|
| `credit_spread` | AKShare `bond_china_yield`（中债收益率曲线） | `tsy_3y, tsy_5y, aaa_3y, aaa_5y, bank_aaa_3y, bank_aaa_5y, spread_aaa_3y, spread_aaa_5y` | 信用利差 = 中债中短期票据 AAA 曲线 − 国债曲线（3 年 / 5 年）。**区别于既有的 `cn_spread_10y_2y`，那是期限利差**。该接口**单次查询跨度超过约一年会静默返回空表**（不报错），`_fetch_credit_yield` 因此按自然年分段抓取；来源返回空表时记 WARNING 而不是静默跳过 |
| `lpr` | AKShare `interest_rate_lpr_em` | `lpr_1y, lpr_5y` | 贷款市场报价利率（单位 %）。**两种频率并存**：2013-10-25 ~ 2019-08-19 为旧 LPR，日频且仅有 `lpr_1y`（`lpr_5y` 为空）；2019-08-20 起为每月 20 日发布一行（遇节假日顺延，含未变动月份），两个期限齐全。源表混有 1991 年起的贷款基准利率行（LPR 两列全空），落盘前已丢弃 |
| `shibor` | Tushare `shibor` | `on, 1w, 1m, 3m, 6m, 1y` | 上海银行间同业拆放利率，日频 |

- 由 `MacroDownloader._download_cn_rates()` 与 `_download_credit_spread()` 落盘，已接入 `init_db` / `update_db` 的第 8 步。三类均为**全量重取后整表覆盖**（`_replace_or_keep`），不沿用追加写入；覆盖前校验新结果的非空单元格数不少于既有文件的 90%，否则拒绝覆盖并告警（防来源分段缺失时用残缺历史换掉完整历史）。
- **仍未补齐**：DR007 / 回购利率（Tushare 无权限、AKShare 未找到稳定接口）；通胀预期与经济增长预期（无直接口径数据）；
  MLF / 准备金率 / 公开市场操作。这些在接入前，`evaluate_market_condition()` 不得假装使用了它们。
- 交叉验证（2026-12-20 已执行）：`credit_spread.tsy_5y`（中债登官网直连）与既有 `bond_yield.cn_5y`（东财数据中心）在 2024-01-02 ~ 2026-12-18 的 738 个共同交易日**逐日差值均为 0**。注意这是两条独立抓取通道的一致性验证，原始发布方同为中债登。
- **消费端**（`agents/macro_liquidity.py:liquidity_credit_snapshot()`，2026-12-20 新增）：把三类新数据整理成「流动性与信用状态」快照，
  挂到 `evaluate_market_condition()` 返回值的 `indicators["liquidity_credit"]`。设计约束：
  1. **不改既有 regime 标签**。`regime / risk_mode / confidence / trigger_reason` 四个字段在新数据有无的情况下必须完全一致
     （验收：同一输入下两种情形逐字段相等）。
  2. **只用历史分位，不设凭空的绝对阈值**。每个指标给出：当前水平、20 日变化（bp）、水平分位、20 日变化分位。
     分位窗口为最近约 3 年交易日；数据历史不足时用全部可用历史（**至少 120 个观测**，不足则为 `None`，不硬算）。
     因此字段名 `pct_3y` 表示窗口上限而非保证——SHIBOR 自 2024-01 起才有数据，其分位实际基于约 2 年。
  3. **只是状态描述，不是交易信号**。`flags` 仅在分位进入两端极值（≥90% 或 ≤10%）时标记，例如 `credit_spread_high`（利差水平处于 3 年 90% 分位以上）、
     `credit_spread_widening_fast`（20 日走阔幅度处于历史 95% 分位以上）、`shibor_rising_fast`、`lpr_cut_recent` / `lpr_hike_recent`（60 天内降/升息）。
     **这些标记对未来收益没有任何验证，在通过 `research/factor_eval.py` 或 regime 回测之前不得用于调仓决策。**

```python
import data.store_macro as store_macro

store_macro.save(data_type, df) -> None              # 追加去重（keep="last"）
store_macro.replace(data_type, df) -> None           # 整表覆盖（换源/全量重取）
store_macro.load(data_type, start=None, end=None) -> Optional[DataFrame]
store_macro.exists(data_type) -> bool
store_macro.last_date(data_type) -> Optional[str]
```

`data_type` 取值（全部 14 项均已落地）：`bond_yield`（含美债）/ `m2` / `cpi_ppi` / `pmi` / `shrongji` / `cny_usd` / `us_bond_yield`（派生）/ `vix` / `dxy` / `oil_wti` / `copper_lme` / `sp500` / `hsi` / `fed_rate`

`update_db()` 已覆盖全部下载项（含汇率与境外指标）；CLI：`main.py update-macro`（`update-all` 第 6 步同路径）。
主要来源（2026-09-22 换源后）：
- `cpi_ppi`：东财 `macro_china_cpi` + `macro_china_ppi`（原金十源已停更至 2025-09），整表覆盖写入
- `shrongji`：Tushare `sf_month`（单位：inc_month/inc_cumval 亿元，stk_endval 万亿元），AKShare 商务数据中心为备用
- `cny_usd`：国家外汇管理局中间价 `currency_boc_safe`（列 `usd_cny`，元；原 `currency_boc_sina` 接口内置日期参数已过期）
- `dxy`：东财 push2his 直连 `secid=100.UDI`（备用域名 91 前缀/HTTP，主域名 TLS 常被重置）→ 新浪外汇日K `DINIW`（独立于东财）→ AKShare `index_global_hist_em`
- `oil_wti`：新浪外盘期货 `futures_foreign_hist(symbol="CL")`（WTI，备源 OIL 布伦特）；**已修复历史 bug（上海金基准价曾被误存为 oil_wti）**
- `copper_lme`：新浪外盘期货 `futures_foreign_hist(symbol="CAD")`（LME 铜，美元/吨）
- `fed_rate`：东财数据中心 `RPT_ECONOMICVALUE_USA`（联邦基金利率目标上限/下限，列 `target_upper`/`target_lower`，日期取议息公布日）
- `us_bond_yield`：派生文件，每次下载 `bond_yield` 后自动截取 `us_2y/us_5y/us_10y/us_30y/us_spread_10y_2y/us_gdp_yoy` 写入，`bond_yield` 仍是唯一数据源
- 其余：`bond_yield`=AKShare `bond_zh_us_rate`；`m2`=`macro_china_money_supply`；`pmi`=`macro_china_pmi`；`vix`=`futures_foreign_hist("VX")`；`sp500`=`index_us_stock_sina(".INX")`；`hsi`=`stock_hk_index_daily_sina("HSI")`

### 2.6 moneyflow 域（data/store_moneyflow.py）

> 台阶二新建：资金流与情绪类原始数据独立成域（拆分自原 tushare + factor 域）。

```python
import data.store_moneyflow as store_mf

# 支持 code分片 / date分片 / 单文件 三种存储模式（market: cn 默认 / hk）
store_mf.save(data_type, df, code=None, date=None, market="cn") -> None
store_mf.load(data_type, code=None, date=None, start=None, end=None, market="cn") -> Optional[DataFrame]
store_mf.load_asof(data_type, code=None, as_of=None, lookback=None, market="cn") -> Optional[DataFrame]
store_mf.exists(data_type, code=None, date=None, market="cn") -> bool
store_mf.list_codes(data_type, market="cn") -> List[str]
store_mf.list_dates(data_type, market="cn") -> List[str]
store_mf.last_date(data_type, code=None, market="cn") -> Optional[str]
store_mf.stats() -> dict
```

`load_asof` 只返回 `as_of` 当日及以前的数据，`lookback` 限制最近 N 行；
策略回测必须使用该接口，扫描（`as_of=None`）等价于最新数据。

> 数据质量审计：`venv/bin/python3 -m tools.data_quality_audit --limit 200`。
> 停牌日可能保留“前收 OHLC + 成交量 0/NaN”的残留行；回测成交判定必须要求
> `volume > 0`，否则会在停牌日错误成交。

`data_type` 取值：
- code分片：`stock`（个股资金流）/ `margin`（融资融券）/ `hk_hold`（北向个股持股）
- date分片：`industry`（行业资金流）/ `top_list`（龙虎榜汇总）/ `top_inst`（龙虎榜席位明细）/ `block_trade`（大宗交易）
- 单文件：`market`（大盘资金流）/ `northbound`（北向资金）

**资金主体域字段说明**（来源 Tushare，供 `agents/smart_money_agent.py` 三支柱画像）：

| 类型 | 来源接口 | 关键字段 | 说明 |
|---|---|---|---|
| top_inst | `top_inst` | trade_date, ts_code, exalter, buy, buy_rate, sell, sell_rate, net_buy, side, reason | 龙虎榜买卖席位明细；`exalter` 为席位名（含机构专用/股通专用/营业部），`side` 为买卖榜分组，存在买卖榜镜像重复行，需按 (date,ts_code,exalter,reason,buy,sell) 去重 |
| block_trade | `block_trade` | trade_date, ts_code, price, vol, amount, buyer, seller | 大宗交易逐笔（买卖双方席位）；用于大宗买方资金方向 |
| hk_hold | `hk_hold` | trade_date, ts_code, code, name, vol, ratio, exchange | 北向个股持股（vol/ratio）；**普通积分账户为季度披露**（2025Q1 起），非日频，需按披露点解读 streak |

> 口径：`net = Σbuy - Σsell`（已排除 `side` 镜像重复）；席位标签来自规则匹配/推断，非官方认定。

**margin（D7 情绪因子）字段说明**（来源 Tushare `margin_detail`，均为个股级别；字段需求来源见 `docs/requirements.md` D7 节）：

| 字段 | 说明 |
|---|---|
| ts_code | 股票代码 |
| trade_date | 交易日期 |
| rzye | 融资余额（元） |
| rzmre | 融资买入额（元） |
| rzche | 融资偿还额（元） |
| rqye | 融券余额（元） |
| rqyl | 融券余量（股） |
| rqmcl | 融券卖出量（股） |
| rqchl | 融券偿还量（股） |
| rzrqye | 融资融券余额合计（元） |

> 注：`margin_detail` 不含市场级聚合字段（如全市场两融余额合计）。市场级数据需另用 Tushare `margin` 接口，当前未接入。

### 2.7 events 域（data/store_events.py）

> 事件域需求定义见 `docs/requirements.md` D8 节
> E1/E2/E3 存储接口已建设。E1 用单文件 `calendar.json`，E2 按 `corporate/{code}.json` 分片，E3 按 `market_shock/{event_id}.json` 归档。

```python
import data.store_events as store_events

# E1 定期事件日历
store_events.save_event_calendar(events: list[dict]) -> None      # 增量合并，按 event_id 去重
store_events.load_event_calendar() -> list[dict]                  # 返回全部 E1 事件（无过滤参数）
store_events.get_active_event_windows(date: str = None) -> list[dict]
    # 返回指定日期处于窗口期内的所有事件（pre_window/post_window 范围内）

# E2 企业事件
store_events.save_corp_events(code: str, events: list[dict]) -> None   # 增量合并，默认填 source/phase
store_events.load_corp_events(code: str) -> list[dict]
store_events.has_reduce_window(code: str, date: str = None) -> bool
    # 判断指定股票在指定日期是否处于大股东减持窗口期（对应 RC7）

# E3 突发事件
store_events.save_market_shock(event: dict) -> None
store_events.load_market_shocks(date: str = None) -> list[dict]   # 可按 date 过滤
```

> Tool Layer 封装：`agent_tools.get_active_event_windows()` / `check_reduce_window()` 在上述接口之上返回结构化 dict，供 Agent 调用。

**E1 事件字段：**

| 字段 | 类型 | 说明 |
|---|---|---|
| event_id | str | 唯一标识，如 `FED_FOMC_20260612` |
| event_type | str | macro / policy / earnings |
| event_name | str | 事件名称 |
| date | str | 事件开始日期 |
| end_date | str | 事件结束日期（单日事件与 date 相同） |
| impact_scope | str | global / cn / sector:行业名称 |
| pre_window | int | 事件前降权天数 |
| post_window | int | 事件后观察天数 |
| confirmed | bool | 时间是否已确认（预期时间 vs 官方公告） |

**E2 企业事件字段：**

| 字段 | 类型 | 说明 |
|---|---|---|
| event_id | str | 唯一标识 |
| code | str | 股票代码 |
| event_type | str | reduce / increase / pledge / dividend / **buyback** / restructure / **unlock**（限售股解禁）/ **forecast**（业绩预告） |
| date | str | 事件发生/公告日期；解禁为解禁日，业绩预告为公告日 |
| end_date | str | 事件结束日期（分红为除权除息日；解禁、业绩预告为 None） |
| detail | dict | 结构化参数（如减持数量、价格区间） |
| source | str | tushare / nlp |
| phase | int | 1=结构化接口，2=NLP 解析 |
| nlp_confidence | float | NLP 解析置信度（Phase 2 填充） |

**E2 新增事件类型（2026-12-20，来源均为 Tushare，字段名已对照接口实测）：**

| 事件 | event_type | event_id | detail 字段 | 抓取方式 |
|---|---|---|---|---|
| 限售股解禁 | `unlock` | `unlock_{ts_code}_{解禁日}` | `float_share`（实际解禁股数）、`planned_share`（计划解禁股数）、`float_ratio`（占总股本，%）、`float_ratio_of_float`（占流通股本，%）、`share_types`（列表）、`holder_count`、`top_holders`（前 5 个股东名，可能不完整）、`holders_complete`、`ann_date`（可能为空） | 东方财富解禁表按解禁日逐日查询：更新窗口内的各天 + 今天起未来 30 天 |
| 业绩预告 | `forecast` | `forecast_{ts_code}_{公告日}_{报告期}` | `report_period`、`type`（预增/预减/扭亏/首亏/续亏/续盈/略增/略减/不确定）、`p_change_min`、`p_change_max`（%）、`net_profit_min`、`net_profit_max`（万元）、`last_parent_net`、`first_ann_date`、`update_flag`、`summary`、`change_reason`（超过 300 字截断） | `forecast` 按公告日逐日抓取 |

- **解禁的清单和合计数取自东方财富解禁表**（数据中心「限售解禁」的批次表 `RPT_LIFT_STAGE`，
  每只股票每个解禁日一行，不受股东人数影响）。按解禁日过滤 `FREE_DATE`，每页 500 行、按页数取全。
  - 字段对应：`CURRENT_FREE_SHARES` 实际解禁数量（万股）→ `float_share`；`ABLE_FREE_SHARES` 计划解禁数量
    → `planned_share`。实际数量为 0（延期或未解禁）时 `float_share` 取计划数量。`TOTAL_RATIO` 占总股本比例
    → `float_ratio`，`FREE_RATIO` 占流通股本比例 → `float_ratio_of_float`。**接口返回的两个比例都是小数**
    （2026-12-21 实测：寒武纪 2024-01-02 的 `TOTAL_RATIO` 为 0.3604，表示 36.04%），乘以 100 后以 % 入库，
    与 Tushare `float_ratio` 的口径一致。`float_ratio_of_float` 可以大于 100%（流通股本很小的新股）。
  - 「当天没有解禁」时接口返回 `success=false`、`code=9201`、`message="返回数据为空"`（2026-12-21 实测，
    周末都是这样），这一种按没有数据处理。其余 `success=false`（如参数错误、限频）按失败处理并计一次失败，
    不能当作「当天没有解禁」；`success=true` 且无数据才算没有。
  - **与 Tushare 交叉核对一致**（2026-12-20 实测）：寒武纪 2024-01-02 东财 15014.3626 万股，
    Tushare 两位股东合计 150,143,626 股；占比 36.0407% 对 36.04%。寒武纪 2026-04-16 为 333.4946 万股、
    0.7909%，Tushare 为 3,334,946 股、0.79%，股东数都是 13。
  - **为什么不用 Tushare `share_float` 作清单**：它按股东逐行返回，单次最多 10000 行且被截断时不报错。
    实测 2026-12-24 当天有 6 只股票解禁，按解禁日查询返回的 10000 行里只剩 3 只（其中一只占了 9976 行）；
    2024 年以来有 154 个解禁日撞到上限。另外它的 `start_date`/`end_date` 过滤的是解禁日而不是公告日，
    按周查询一周就会被截断；`ann_date` 单日查询也有 9807 行。所以它只用来补充股东明细。
- **股东明细来自 Tushare `share_float`**（按单个解禁日查询），只提供 `top_holders` 和 `ann_date`：
  - `top_holders` 按解禁股数排序取前 5 个。同一股东会随不同公告各出现一次，且股数可能不同
    （实测 603219：首次公告 235,236,715 股，临期公告 241,766,802 股，期间发生过转增）。
    **同一股东取最新公告的股数**，`ann_date` 取最早的公告日。不去重、或按股数去重都会算错。
  - 当日返回行数达到 10000 时股东明细不完整，`holders_complete` 记为 false，并在日志中告警；
    清单和合计数不受影响。该步失败时同样只影响 `top_holders`，事件照常保留。
  - `float_ratio` 是按**解禁当时**的总股本计算的。寒武纪 2024-01-02 解禁占比 36.04%，
    用当时总股本 4.17 亿股计算为 35.96%，用当前总股本 6.29 亿股计算只有 23.88%。
- 公告日不能作为解禁的抓取依据：解禁日在 30 天以外的记录要等它进入窗口才入库，
  `upcoming_unlocks` 的查询范围也以 30 天为限。
- 指定股票逐只更新时，解禁取该股在东财的全部解禁批次并保留最新 10 条（按解禁日），
  业绩预告保留最新 10 条（按公告日）。
- **业绩预告必须按自然日抓取**：接口只接受单个公告日或单只股票，不接受日期区间；周六也有公告
  （实测 2026-01-31 为 633 行），所以不能用交易日历。
- **业绩预告的断点**：`data/events/_sync_meta.json` 记录已完整抓取到的公告日（`forecast_done`）。
  增量更新从该日期的下一天抓到目标日，连续成功的最后一天成为新的断点；某一天失败时断点停在它前一天。
  首次运行没有断点，按更新范围的起始日抓起。
- 查询接口（`data/store_events.py`）：
  `upcoming_unlocks(code, as_of=None, within_days=30)` 返回 `as_of` 起 `within_days` 天内的解禁事件；
  `latest_forecast(code)` 返回最新一条业绩预告；
  `has_negative_forecast(code, within_days=90)` 判断近 `within_days` 天内是否有类型为
  预减/首亏/续亏，或净利润上限为负的预告。
- **Tushare 单次查询最多返回 10000 行**，行数被截断时接口不报错。按股票查询战略配售对象极多的新股时
  也会被截断（实测 301459 返回正好 10000 行）。业绩预告按单日查询，实测单日最多 633 行，不受影响。

**E3 突发事件字段：**

| 字段 | 类型 | 说明 |
|---|---|---|
| event_id | str | 唯一标识 |
| date | str | 事件日期 |
| event_type | str | geopolitical / natural / tech_shock / policy_shock |
| description | str | 事件描述 |
| trigger | str | proxy_indicator / llm_news / manual |
| market_impact | dict | 指数涨跌幅、受影响板块 |
| source_url | str | 新闻来源（Phase 2+） |

---

### 2.8 fund 域（data/store_fund.py，Phase 2）

> 基金/ETF 数据，供板块/ETF 资金画像（`agents/capital_profiler.py` level='sector_etf'）。

```python
import data.store_fund as store_fund
store_fund.save(data_type, df, code=None)     # data_type: basic/share/nav/index_weight
store_fund.load(data_type, code=None, start=None, end=None)
store_fund.load_etf_index_map() / save_etf_index_map(mapping)
```

- `basic`：ETF 列表（单文件）；`share`/`nav`：按 ETF 代码；`index_weight`：按指数代码（月度）。
- 数据源：Tushare `fund_basic` / `fund_share` / `fund_nav` / `index_weight`（均 2000 分档，当前 token 可用）；`fund_portfolio`（5000 分）未用。
- 下载器：`data/downloader_fund.py`（`init_basic` / `build_etf_index_map` / `fetch_share` / `fetch_nav` / `fetch_index_weight` / `update_etf_fund`）。

### 2.10 analyst 域（data/store_analyst.py，2026-12-20 新增）

分析师预期是五维 review 中完全空白的一维。数据源为 Tushare `report_rc`（卖方盈利预测/评级明细）。

```python
import data.store_analyst as store_analyst

store_analyst.save(df) -> None                                  # 追加去重（code, report_date, org_name, quarter）
store_analyst.load(start=None, end=None, codes=None) -> Optional[DataFrame]   # 长表
store_analyst.last_date() -> Optional[str]

from data.downloader_analyst import AnalystDownloader
AnalystDownloader(pro).init_db(start, end=None, max_days=None)   # 按交易日逐日抓取
AnalystDownloader(pro).update_db(days=10)                        # 补最近 N 个交易日
```

**长表字段**：`code`（6 位）、`report_date`、`org_name`（机构）、`quarter`（预测的会计期，如 `2026Q4` 表示 2026 年度）、
`eps`（预测每股收益，元）、`np`（预测净利润，万元）、`tp`（目标价）、`rating`，以及 `pe, roe, max_price, min_price`。

**⚠️ 两个必须知道的数据限制（2026-12-20 实测）**

1. **接口限频 1 次/分钟**（当前积分档）。只能按日期批量抓（`report_date=YYYYMMDD`），不能按股票抓全量；
   回补历史须按交易日逐日进行，默认每次调用间隔 61 秒。
2. **市场覆盖很窄**：单日批量实测只返回约 26 只股票、77 条研报。所以本域只覆盖「有研报入库的股票」，
   **不能当作全市场一致预期**；一致预期类因子的缺失值占比会很高，覆盖率必须如实报告。

**衍生指标**（`research/analyst.py`，研究轨，全部按公告日做 point-in-time）：

| 指标 | 定义 |
|---|---|
| 一致预期 EPS | 截至当日、各机构**最近一次**对某会计年度的预测 EPS 的平均值（同一机构多份研报只取最新）。研报在**发布当日即视为可见**（日频策略次日开盘成交，不构成未来函数） |
| 覆盖分析师数 | 截至当日、近 180 天内对该股该年度发布过预测的机构数 |
| 预期修正 | `consensus(t) / consensus(t − N 日) − 1`，默认 N=30 / 90 |
| 盈利超预期 | 实际 EPS − 一致预期 EPS（需与财务数据对齐，**尚未实现**） |

> 上线门槛同因子：先过 `research/factor_eval.py`；因覆盖窄，评估时必须同时报告覆盖率与「仅覆盖样本」的偏差风险。

### 2.11 财务原始科目域（data/store_finstmt.py，2026-12-20 新增）

**为什么需要新层**：2.3 的 fundamental 域存的是东财/BaoStock 的**财务分析比率**（ROE、净利率、各周转率等），
2026-12-20 实测只有 **11 个季度（2024Q1 起）**，且没有任何绝对值科目——没有营收规模、没有资本开支、
没有单季同比。因此营收体量、资本开支率、自由现金流、单季增速、盈利超预期这些都无从算起。
为不破坏既有 5 个 `data_type` 的契约，原始科目另起一层，不改 fundamental 域。

**来源与限制**（2026-12-20 实测）：Tushare，**必须逐只股票调用**（按报告期全市场取需要 `ts_code`，当前积分档不允许），
实测约 250 次/分钟，三张表 × 约 5200 只 ≈ 62 分钟，因此下载必须**可断点续跑**。

**起始期**：默认 `20150101`（2026-12-20 由 `20210101` 提前）。逐只调用一次会返回该股票自起始期起的**全部报告期**，
所以提前起始期**不增加调用次数**，只是每只股票多约 20 期数据。历史拉长后才能计算多年同比、
跨越完整库存与资本开支周期的指标。

| `data_type` | 接口 | 字段（单位：元 / %） | 口径 |
|---|---|---|---|
| `income` | `income` | `total_revenue`（营业总收入）, `revenue`（营业收入）, `n_income_attr_p`（归母净利润）, `operate_profit` | 累计值（年初至今） |
| `cashflow` | `cashflow` | `n_cashflow_act`（经营活动现金流净额）, `c_pay_acq_const_fiolta`（购建固定资产、无形资产和其他长期资产支付的现金） | 累计值 |
| `fina` | `fina_indicator` | `q_netprofit_yoy`, `q_sales_yoy`（**单季**归母净利润 / 营收同比，%）、`ebitda`, `roe_waa`, `netprofit_margin` | `q_*` 为单季口径，其余为累计口径 |

每行都带 `ann_date`（公告日）、`f_ann_date`（实际公告日）、`update_flag`（0=原始报表，1=调整后报表）。
**同一报告期可能有多行**（更正公告会新增一行），存储不去重这些版本，由读取方按需选择。

```python
import data.store_finstmt as store_fs

store_fs.save(code, df, data_type) -> None                       # 按 (end_date, ann_date, update_flag) 去重
store_fs.load(code, data_type, as_of=None) -> Optional[DataFrame]
store_fs.exists(code, data_type) -> bool
store_fs.last_date(code, data_type) -> Optional[str]              # 最新报告期
store_fs.list_codes(data_type) -> list

from data.downloader_finstmt import FinstmtDownloader
FinstmtDownloader(pro).update_db(codes=None, start="20150101")    # 断点续跑，返回 updated/skipped/failed
```

**断点续跑规则**（两条都要满足才跳过一只股票）：

1. **最新报告期已到位**：依据 Tushare `disclosure_date`（披露日历，每个报告期一次调用）取该股「实际披露日 ≤ 今天」
   的最新报告期为目标期，本地三张表都达到目标期才算到位。披露窗口期内只重抓已披露的股票。
   `disclosure_date` 不可用时退回兜底规则：季末满 45 天。
2. **历史已按不晚于本次的起始期抓过**：下载器在 `data/finstmt/_fetch_meta.json` 逐只记录 `{done: {代码: 抓取时使用的起始期}}`。
   某只股票记录的起始期不晚于本次 `start` 才允许跳过。
   - 本次 `start` 不早于各股票的记录：已到位的股票可跳过；
   - 本次 `start` 更早（把历史往前扩）：全部股票重抓一遍（约 1 小时），过程中每 200 只落盘一次，
     中断后重跑同一命令可从断点继续。
   - 逐只记录而不是记一个全局起始期：若先按 2015 年建立记录、之后有人以 2021 年为起始期调用，
     新抓的股票会缺少 2015~2020 年的历史，不能被当作已覆盖。

> 不能用「本地最早报告期是否早于起始期」判断历史是否已覆盖：2015 年之后上市的公司永远满足不了这个条件，
> 每次更新都会被重抓，每周要多出几千次无意义的调用。

**时点正确性（point-in-time）**：`load(..., as_of="2026-08-01")` 对每个报告期只返回**当时可见的版本**——
取 `ann_date <= as_of` 中公告日最晚的一行；公告日相同时取调整后版本（`update_flag=1`）。
这样在更正公告发布之前，读到的是更正前的数值，不会把「后来才知道的数」泄露回过去。
`as_of=None` 返回每个报告期的最新版本。

**衍生指标**（`research/finstmt.py`，研究轨）：

| 指标 | 定义 | 注意 |
|---|---|---|
| 单季值 | 一季度 = 累计值；其余季度 = 本期累计 − 上一季度累计（同一会计年度内） | 上一季缺失则为 NaN，不跨年相减 |
| 资本开支率 | `c_pay_acq_const_fiolta / total_revenue` | 两者同为累计口径可直接相除；**有明显季节性**，应比较同期或滚动四季，不要跨季度直接比 |
| 自由现金流 | `n_cashflow_act − c_pay_acq_const_fiolta` | 累计口径 |

> 仍缺：资产负债表原始科目（有息负债、商誉、存货等）；盈利超预期（SUE）需与分析师预期按公告日对齐，未实现。

### 2.9 代码映射公共工具（data/symbols.py）

项目内部主键是 6 位纯数字；对外接口需要带交易所后缀的 `ts_code`。2026-12-20 之前该映射散落在 8 个文件且规则
不一致（例如 `92xxxx` 北交所代码：`downloader_tushare` 归 BJ，`downloader_moneyflow`/`downloader_events`/`fetcher` 归 SH 或 SZ）。
现统一到 `data/symbols.py`，**新增代码一律引用本模块，禁止再手写 `startswith` 规则**。

```python
from data.symbols import norm_code6, stock_ts_code, fund_ts_code, index_ts_code, hk_ts_code, to_ts_code
```

| 函数 | 规则 | 示例 |
|---|---|---|
| `norm_code6(code)` | 去交易所后缀与空白，返回纯代码 | `"600519.SH"` → `"600519"` |
| `stock_ts_code(code)` | A 股：`6`→SH；`4`/`8`/`92`→BJ；其余 `9`→SH（B 股）；其余→SZ | `920819`→`.BJ`，`900957`→`.SH`，`000001`→`.SZ` |
| `fund_ts_code(code)` | 场内基金：`15`/`16`/`18`→SZ，其余→SH | `159516`→`.SZ`，`510300`→`.SH` |
| `index_ts_code(code)` | 指数：`0`/`8`/`9` 开头→SH，其余→SZ（沿用既有规则） | `000300`→`.SH`，`399006`→`.SZ` |
| `hk_ts_code(code)` | 港股：5 位数字补齐 → `.HK` | `700`→`00700.HK` |

- 已带后缀的输入原样返回（后缀转大写），便于幂等调用。
- 已知局限：中证系列指数（`93xxxx`/`95xxxx` 等）在 Tushare 使用 `.CSI` 后缀，`index_ts_code` 尚未区分，沿用既有行为；
  `fetcher.py` 的 `_get_daily_tushare` 仍保留旧规则，待其单测补齐后再切换。

---

## 三、下载器接口

### 3.1 market 域（data/downloader_tushare.py — 主链路）

> **2026-06-17 迁移完成**：K线主下载源从 BaoStock 切换为 Tushare。
> `main.py` 的 `_build_kline_downloader()` 自动选择：有 `TUSHARE_TOKEN` 走 tushare，无则降级 baostock。

```python
from data.downloader_tushare import TushareKlineDownloader
import tushare as ts

pro = ts.pro_api(token, timeout=20)   # 单接口硬超时20s
dl = TushareKlineDownloader(pro)
dl.init_db(start="2024-01-02", end=None, force=False,
           types=["stock", "index", "etf"]) -> dict
dl.update_db(end=None, types=["stock", "index", "etf"]) -> dict
dl.refresh_recent(days=5, types=["stock"], codes=None) -> dict  # force 覆盖，修复异常
```

> **可靠性（2026-11-19）**：Tushare 在 HTTP 非 2xx 时会静默返回空表，`stock_basic/index_basic/fund_basic/hk_basic`
> 统一走 `data/tushare_utils.call_nonempty`（重试耗尽即抛错），避免空列表被当成"无需更新"。
> `_settled_end` 在 16:00 前把目标日回退到上一交易日；每日脚本以启动时刻快照 `TARGET_TRADE_DATE`
> 传给 K 线与 moneyflow，整轮运行不因跨过收盘而切换目标日。
> 另有 CLI `repair-kline --days N [--types ...] [--codes ...]` 强制刷新最近 K 线。
> `backfill-valuation [--codes ...] [--start 2024-01-02]`（2026-12-20）：为存量 K 线补 `daily_basic` 的股息率与市值列，
> 只填充空值、逐只处理、失败跳过并计数，可重复执行。

数据源映射：
- stock：`pro_bar(adj='hfq')` + `daily_basic`（pe/pb/ps/turn + 2026-12-20 起的 dv_ratio/dv_ttm/total_mv/circ_mv）
  + `adj_factor`（按交易日批量取全市场，写回 `adj_factor` 列，供执行层反算原始价）
- index：`index_daily`，preclose 由 `close.shift(1)` 补（指数不复权）
- ETF：`pro_bar(asset='FD', adj=None)` + `fund_adj` **后复权**：`price × factor`（与 A 股个股 hfq 同口径）

单位换算（Tushare → 本地 schema）：
- `vol`（手）× 100 → `volume`（股）
- `amount`（千元）× 1000 → `amount`（元）
- `trade_status` 全量置 "1"（tushare 无停牌字段，后续可用 `suspend_d` 精化）
- `is_st` 全量置 "0"（后续可用 `namechange` 精化；scanner 用股票名过滤ST，不依赖此列）
- `pcf_ttm` 全量 NaN（`daily_basic` 不返回 `pcf_ncf_ttm`，无下游依赖）

容错机制：每只下载套 `ThreadPoolExecutor` 超时包装（`_PER_STOCK_TIMEOUT=45s`），防止 TCP 半开连接死卡。

**旧 BaoStock 下载器（data/downloader.py）保留**，作为无 token 时的降级备用，不删除。

BaoStock → store 列名映射（旧）：`tradestatus→trade_status, pctChg→pct_chg, peTTM→pe_ttm, pbMRQ→pb_mrq, psTTM→ps_ttm, pcfNcfTTM→pcf_ttm, isST→is_st`

### 3.2 港股下载器（data/downloader_hk.py，2026-08 新增）

> **主源 AKShare、非 Tushare 的原因**：Tushare `hk_daily` 在当前账号限频 **1次/小时**，远不能满足批量下载；AKShare `stock_hk_daily`（Sina，1.20.46 起更名 `stock_hk_hist_sina`）返回全历史、无明显限频，故设为主源。Tushare `hk_daily` 无 `hk_daily_adj` 权限（2026-12-22 实测报无权限），无法提供后复权，**不再作为兜底**（避免把不复权价写进后复权序列）。

```python
from data.downloader_hk import HKDownloader

dl = HKDownloader(connect_only=True)          # True=仅港股通标的（默认）/ False=全部港股
dl.init_db(start="2020-01-02", end=None, force=False)   # 全量初始化（断点续传）
dl.update_db(end=None)                                  # 增量更新
```

- **港股通（南向）标的优先**：默认 `connect_only=True`。成分列表来源 AKShare `stock_hk_ggt_components_em`（东财，失败重试 3 次）→ Tushare `hk_hold`（南向持股近似列表）→ 全市场降级；缓存 `data/meta/hk_connect.json` 当日有效，45 天内缓存可兜底。
- 证券列表 `hk_basic`（Tushare）；上市日期索引写入 `ipo_dates.json` 的 `hk:*` 键，并额外记录 `hk_connect` 标志。
- 时效保护：`init_db`/`update_db` 在 16:15（收盘+数据落定）前运行时，目标日自动回退到昨日；抓取窗口内无新数据视为**跳过**（不计失败）。
- 复权：每只股票请求 `adjust=""` 原始价 + `adjust="hfq-factor"` 因子表，按上表加法模型计算后复权
  （存 `adj_factor`/`adj_cash`）；`preclose`/`pct_chg` 在**全历史**后复权序列上计算后再按窗口切片。
  接口名经 `data/ak_compat.py` 兼容层解析（旧名 `stock_hk_daily` → `stock_hk_hist_sina`，签名与返回列兼容）。
- 存量迁移：`python main.py repair-hk-adj`（全量或 `--codes`）重抓全历史后复权并整表替换，保留原文件
  里的 `pe_ttm`/`pb_mrq`/`pcf_ttm` 估值列。
- 容错：与 A 股下载器一致，单只 wall-clock 硬超时 `_PER_STOCK_TIMEOUT=45s`；新浪抓取失败按失败计数、下次重试。

CLI（`main.py`）：
```
python main.py init-hk [--start 2020-01-02] [--force] [--full]   # --full=全部港股
python main.py update-hk [--full]
python main.py update-hk-valuation [--full] [--period 近三年|近一年]  # PE/PB/PCF，合并进 K 线
python main.py update-hk-moneyflow [--full]        # 港股资金流（东财，滚动约100个交易日）
python main.py update-hk-financials [--full]       # 港股财务（三表+成长/杜邦指标）
python main.py update-hk-events [--full]           # 港股分红事件 → events E2
python main.py update-cn-pcf [--codes ...]         # A股 pcf_ttm（百度市现率）
```
`update-all` 已含港股 K 线/估值/资金流/财务/分红事件与 A股 PCF；`inspect kline <code> --market hk` 可直查港股 K 线（含 pe_ttm/pb_mrq/pcf_ttm）。

**港股估值（PE/PB/PCF）**：来源百度股市通 `gushitong.baidu.com/opendata`（需带 UA/Referer，akshare 封装未带头会失败；亿牛网接口已停更至 2022-07，东财 `stock_hk_valuation_comparison_em` 只有快照）。逐只抓取 `市盈率(TTM)`/`市净率`/`市现率` 后按日期合并进 K 线文件；近三年为日频（约 1096 点），港股通约 1011 只、全量约 30 分钟。

**港股其他数据（批次1，2026-09-23）**：
- 资金流：东财 `fflow/daykline`（`secid=116.xxxxx`，91/http 域名回退），主力/超大/大/中/小单净额+占比，滚动约 100 个交易日、逐日累积 → `data/moneyflow/hk/stock/`。东财 push2 为**令牌桶限流**，突发过快会对源 IP 连接重置（`RemoteDisconnected`）并封禁较长时间：抓取按**最小间隔 1.5s/只**限速（`_FFLOW_MIN_INTERVAL`）+ 单只重试 2 轮（`_FFLOW_RETRIES`，轮换域名），**连续失败 8 只熔断**提前中止（`_FFLOW_MAX_STREAK`），避免限流期空刷全市场。批量步骤失败率过高时 `_check_bulk_result` 使进程退出码非零，`update_daily.sh` 记为失败步骤。
- 财务：AKShare 东财 `stock_financial_hk_report_em`（利润表/资产负债表/现金流量表，长表 pivot）→ profit/balance/cashflow；`stock_financial_hk_analysis_indicator_em` 拆成 growth/dupont → `data/fundamental/hk/`
- 分红事件：`stock_hk_dividend_payout_em` → events E2（`event_type=dividend`，`source=akshare`；港股 5 位代码与 A 股 6 位不冲突）
- 暂不可行：港股两融/卖空（需港交所沽空报表，无免费 API）、减持/质押（港交所权益披露无 API）、市销率 PS 历史（百度不提供，可用总市值÷营收TTM 计算，批次2）

### 3.3 其他域下载器

```python
from data.downloader_meta import MetaDownloader
from data.downloader_fundamental import FundamentalDownloader
from data.downloader_factor import FactorDownloader
from data.downloader_macro import MacroDownloader
from data.downloader_tushare import TushareDownloader

MetaDownloader().init_db(start="2024-01-02")
MetaDownloader().update_db()                    # 每周更新

FundamentalDownloader().init_db(start_year=2024, force=False)
FundamentalDownloader().update_db()             # 每季度更新

FactorDownloader().init_db(start="2024-01-02")
FactorDownloader().update_db()                  # 每日更新

MacroDownloader().init_db(start="2024-01-01")
MacroDownloader().update_db()                   # 增量更新（含汇率/境外指标）

TushareDownloader().init_db(start="2024-01-01")     # 全域：moneyflow/daily/top_list/margin/moneyflow_ind/moneyflow_mkt
TushareDownloader().init_moneyflow(start="2010-01-01")
TushareDownloader().init_daily(start="2024-01-01")  # 同步下载 daily + daily_basic
TushareDownloader().init_top_list(start="2024-01-01")
TushareDownloader().init_margin(start="2024-01-01")
TushareDownloader().update_db()                     # 每日增量更新全域
```

moneyflow 域下载器（`data/downloader_moneyflow.py`）新增资金主体类接口：

```python
from data.downloader_moneyflow import MoneyflowDownloader

dl = MoneyflowDownloader()
dl.init_top_inst(start="2024-01-01")        # 龙虎榜席位明细（按交易日分片）
dl.init_block_trade(start="2024-01-01")     # 大宗交易（按交易日分片）
dl.update_hk_hold(["000001", "600519"])     # 北向个股持股（按代码，季度披露，逐只拉取）
# update_db() 已包含 top_inst / block_trade；hk_hold 按需单独拉取（未纳入默认流程）
```

> `update_db()` 的 `stock`/`margin` 每日增量按**交易日批量**：`moneyflow(trade_date=)` / `margin_detail(trade_date=)`
> 一次返回全市场（~5573 / ~2001 行，无 5000 行截断），请求数从逐只 ~5500 次降到每交易日 1 次；落盘仍按
> `{code}.parquet` 分文件（`_update_stock_by_date` / `_update_margin_by_date` / `_save_grouped`）。仅覆盖"活跃"
> 股票缺口（`_recent_floor` 排除长期停牌/退市），首次/空库自动转 `init_stock`。逐只旧方法 `_update_stock`/`_update_margin` 保留备用。

events 域下载器为函数式接口（非类）：

```python
from data.downloader_events import init_events, update_events, build_calendar, download_all_corp_events

init_events(year=None)            # E1 日历生成 + E2 企业事件全量下载
update_events(codes=None)         # E1 补充 + E2 近3月增量（codes=定向更新指定股票）
build_calendar(year=None)         # 仅生成 E1 定期事件日历
download_all_corp_events(codes=None, start="2024-01-01", end=None)  # E2 减持/增持/质押/分红/回购
```

> E2 全市场默认走**按日期批量**（`codes=None`）：减持按月、回购按周（单次上限 2000 行）、质押逐日探测
> `pledge_stat(end_date=)`、分红按交易日 `dividend(ann_date=)`，合计约百余次调用，全市场约 1~2 分钟（原逐只
> ~2.2 万次调用 / ~1.5 小时）。落盘仍按股票 `{code}.json` 增量合并。
> 指定 `codes` 时逐只补齐（4 接口均计入失败统计），受 Tushare 限频（~200 次/分钟）约束；
> 所有事件接口调用经统一节流（`_EVENT_RATE_PER_MIN=180`/接口）+ 退避重试。补单用 `update-events --codes ...`。

---

## 四、网络数据获取（data/fetcher.py）

```python
from data.fetcher import DataFetcher

fetcher = DataFetcher(DATA_SOURCE)
fetcher.get_stock_list() -> DataFrame          # 全市场股票列表
fetcher.get_daily(code, start, end, adjust="qfq") -> DataFrame
fetcher.get_realtime(codes: list) -> DataFrame
fetcher.get_financial(code) -> DataFrame
```

- AKShare 为主，BaoStock 为备，`_with_fallback` 自动降级
- 内置 pickle 缓存（`cache_days=1`，路径 `data/.cache/`）
- BaoStock 不是线程安全的，多线程场景下每个线程独立 login/logout

---

## 五、数据源说明

| 数据源 | 用途 | 限制 |
|---|---|---|
| **Tushare Pro（主）** | K线日线（stock/index/ETF）/ fundamental / moneyflow / meta（申万SW2021）/ 港股证券列表 `hk_basic` / macro 社融 `sf_month` | 已付费，积分充足；单接口超时20s；需配置 `TUSHARE_TOKEN`；`hk_daily` 限频 1次/小时 |
| BaoStock（备） | K线降级备用（无 token 时自动切换）；历史基线保留在 `data/market_baostock/` | 免费，连接偶尔不稳定 |
| AKShare | ETF行情（辅）/ macro（CPI/PPI、汇率、VIX/标普/恒生等；DXY 走东财直连、WTI 走新浪外盘）/ northbound / **港股 K 线 `stock_hk_daily`（Sina）与港股通成分列表 `stock_hk_ggt_components_em`** | 免费，东财接口有限流/偶发连接不稳 |
| **腾讯 / 东财公开行情接口**（盘中，`intraday/`） | 实时快照、分时、分钟 K 线、资金流、涨停/炸板池、板块成分；只读，不写 `data/market/**` | 免费、免鉴权、无 Level-2；分钟 K 线回溯约 31 个交易日（靠本地 SQLite 累积）；资金流/封单为行情商推算口径；详见 `docs/intraday.md` |

---

## 六、数据缺口与待办

### 已完成（接口已实现并执行）

moneyflow 域 `stock` / `margin` / `top_list` / `top_inst` / `block_trade` / `hk_hold` / `industry` / `market` / `northbound`；macro 域全部 16 项（`cny_usd` / `shrongji` / `vix` / `dxy` / `oil_wti` / `copper_lme` / `sp500` / `hsi` / `fed_rate` / `us_bond_yield` 等，含 `bond_yield` 内的美债字段；2026-12-20 新增 `credit_spread` / `lpr` / `shibor`）；events 域 E1 日历 + E2 减持/增持/质押/分红/**回购** + E3 结构；**港股 K 线下载器 `downloader_hk.py`（`init-hk`/`update-hk`，港股通标的优先，AKShare Sina 主源）**。

### 待下载（仍未实现下载器或未接入）

| 数据 | 域 | 接口 | 优先级 | 说明 |
|---|---|---|---|---|
| 分钟K线（落日线库） | tushare/mins | Tushare `stk_mins` | P2 | 日内回测所需的**历史分钟线入库**仍未实现；盘中实时分钟 K 线已由 `intraday` 经东财公开接口**只读**获取（不写 `data/market`），见 `docs/intraday.md` |
| 十大流通股东 | tushare/holders | Tushare `top10_floatholders` | P2 | 季频，机构持仓变化 |
| 股东人数 | tushare/holders | Tushare `stk_holdernumber` | P2 | 筹码集中度判断 |
| E3 突发事件自动识别（D8c） | events/market_shock | Phase 2 新闻 API + LLM | P2 | Phase 1 结构已建，内容人工补录 |
| 申万行业 PE/PB | meta/sw_daily | Tushare `sw_daily` | P2 | **Tushare 当前账号无权限**；ETF/L2 估值现用成员股 pe_ttm 聚合代理（见下） |
| ETF 成分股权重 | — | Tushare `fund_portfolio` | P2 | **Tushare 当前账号无权限**；ETF 估值现用 sw_l2_codes 映射代理（见下） |

**ETF 估值数据过渡方案（2026-06-21，决策C）：**
- 细分主题 ETF 三维评分的"估值维度"暂用 **ETF→申万L2 映射聚合代理**：`data/etf_config.json` 的 `sw_l2_codes` 字段把 ETF 映射到申万 L2 行业，复用 L2 三维评分的估值维度（成员股 `pe_ttm` 历史分位中位数）。
- 这是过渡方案，对细分主题不够精确。后续若升级 Tushare 积分解锁 `sw_daily`（官方行业 PE/PB）+ `fund_portfolio`（真实成分股加权），可替换 `agents/etf_agent.py:_valuation_score` 内部实现，接口不变。
- ETF 元数据/政策配置见 `data/etf_config.json`（可进 git，非个人持仓数据）。

### 已知设计问题

| 位置 | 问题 | 优先级 |
|---|---|---|
| `store.py:stats()` | 每次全量读所有 parquet 文件计算行数，5000+文件时极慢 | 低 |
| `store.py:trading_days_since_ipo` | 用自然日而非交易日，命名有误导性 | 低 |
| `fetcher.py:__del__` | `_bs_logged_in` 永远是 False，析构时不执行 BaoStock logout | 低 |
| `downloader.py:_is_trading_day` | 只排除周末，节假日会触发无效更新 | 中 |
| `downloader_moneyflow.py:fetch_hk_hold` | Tushare 普通积分账户北向持股为季度披露（非日频），streak 只能按披露点计数 | 低 |
