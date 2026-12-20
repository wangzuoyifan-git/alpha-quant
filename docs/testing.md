# Alpha量化 — 测试与验证

> 测试分层定义、当前测试文件、关键测试用例模板、运行规范。
> 最后更新：2026-12-20 晚（五维数据补齐：新增因子引擎 / 面板 / 估值字段 / 宏观三类 / 分析师域 / 财务原始科目 / 流动性快照等 11 个测试文件；
> 全量 **972 collected / 970 passed / 2 skipped / 0 failed**，约 97s）。同日早些时候：验收基线修复（注册 `system` 标记使 3 个集成文件恢复收集，并修正 10 个测试自身缺陷，762 passed）。
> 历史：2026-10-28 回测体系 P0/P1
> 新增 `test_execution.py` / `test_pit_data.py` / `test_fast_backtest.py` / `test_portfolio.py` /
> `test_walkforward.py`；重点测试 146 passed）
>
> **项目基础信息见 `docs/project.md`**
> **需求与测试追溯矩阵（含完整 GAP 编号覆盖缺口）见 `docs/traceability.md`**
> **测试级别权威定义及场景对应关系见 `docs/requirements.md` 第六章**

---

## 一、测试分层策略

四个测试级别，详细定义和触发时机见 `docs/requirements.md` 第六章 6.0 节：

```
┌─────────────────────────────────────────────────────┐
│  L4 验收测试                                         │
│  跨真实交易日观察，Phase 1 上线前执行一次             │
│  不可用自动化替代                                     │
├─────────────────────────────────────────────────────┤
│  L3 系统测试（< 30 分钟）                            │
│  允许访问真实数据源（有超时保护）                     │
│  重大变更后、发布前手动触发                           │
├─────────────────────────────────────────────────────┤
│  L2 集成测试（< 10 分钟）                            │
│  依赖本地已有数据，不走网络                           │
│  每次 git commit 前自动运行                           │
├─────────────────────────────────────────────────────┤
│  L1 单元测试（< 1 分钟）                             │
│  无外部依赖，全部 mock，可完全离线运行                │
│  每次 git commit 前自动运行                           │
└─────────────────────────────────────────────────────┘
```

**原则：**
- 网络依赖（DataFetcher、downloader 网络逻辑）一律用 mock，不做真实网络请求
- 数据文件依赖（store.load）用 `tmp_path` fixture 构造临时 Parquet，不依赖本地数据库
- Agent Tool Layer 的测试重点是输入输出契约，不测 LLM 本身

**pytest 标记约定**（`pyproject.toml` 开启 `--strict-markers`，未注册的标记会在收集阶段直接报错）：

| 标记 | 对应级别 | 含义 |
|---|---|---|
| `unit` | L1 | 无外部依赖，全部 mock |
| `integration` | L2 | 依赖本地已有数据，不走网络 |
| `system` | L3 | 系统级端到端校验，允许访问真实数据源（须带 `--timeout`） |
| `slow` | 任意 | 耗时较长，可用 `-m "not slow"` 跳过 |

新增标记时必须同步注册到 `pyproject.toml` 的 `markers` 并更新本表。验收基线：全量收集应无 error
（收集阶段报 `'xxx' not found in markers` 说明有标记未注册，此时集成测试并未真正运行）。

**可移植性与时间稳定性规范**（2026-12-20 基线修复后确立，违反会导致「换个环境 / 过几个月就红」）：

- 子进程调用解释器一律用 `sys.executable`，禁止硬编码 `venv/bin/python3`（Windows 下不存在）。
- 测试内打开的 SQLite 连接必须在离开临时目录前 `close()`；Windows 不允许删除被占用的文件。
- 被测代码以「今天」为基准计算窗口时，必须 monkeypatch 其日期函数（如 `smart_money_agent._today`）固定基准日，
  禁止用绝对日期造数据却不冻结「今天」。
- 断言注册数量时同步维护清单（如 `BUILTIN_STRATEGIES` 成员集合），新增策略时一并更新。

---

## 二、当前测试文件

| 文件 | 覆盖内容 | 状态 |
|---|---|---|
| `tests/test_store.py` | save/load/exists/last_date/stats/IPO 接口 | 已有，覆盖较全 |
| `tests/test_strategies.py` | MACross/MACD_RSI/VolBreakout 信号生成、边界条件、score 范围 | 已有，ETFMomentum 缺失 |
| `tests/test_backtest.py` | BacktestResult 指标计算、数据加载逻辑 | 已有 |
| **`tests/test_execution.py`** | **成交真实性：next-open、涨跌停、T+1、印花税、整手、停牌残留行** | **✅ 22 passed** |
| **`tests/test_pit_data.py`** | **point-in-time 财报/资金流、`ttm_sum` / `ttm_roe`、策略 as-of** | **✅ 11 passed** |
| **`tests/test_fast_backtest.py`** | **快速引擎、生产/研究质量趋势信号一致性、研究模拟器停牌** | **✅ 3 passed** |
| **`tests/test_portfolio.py`** | **组合资金分配、日/月再平衡、回撤熔断、归因** | **✅ 5 passed** |
| **`tests/test_walkforward.py`** | **折切分、实验注册表、walk-forward、参数平台** | **✅ 5 passed** |
| `tests/test_signals.py` | save_signals/load_signals 往返一致性 | 已有 |
| `tests/test_downloader.py` | `_is_trading_day`、日期格式、DEFAULT_START | 已有，仅覆盖工具函数 |
| `tests/test_agent_tools.py` | agent_tools 18 个单元测试（data/strategy/trade） | 已有，全通过 |
| **`tests/test_macro_regime.py`** | **L1 宏观层分层决策测试（阶段一新增）** | **✅ 12 passed, 1 skipped** |
| **`tests/test_industry_rotation.py`** | **L2 行业轮动层 + scanner 行业约束穿透（阶段二新增）** | **✅ 8 passed** |
| **`tests/test_checkpoint_recovery.py`** | **L3 阶段三 Checkpoint 断点续跑（OB-R4/AC14/AC15）** | **✅ 9 passed** |
| `tests/test_panel.py` | 面板契约：截止日自动取值、缓存键含截止日、停牌日整行缺失、换手率缺失不填 0 | 2026-12-20 新增 |
| `tests/test_symbols.py` | 代码映射公共规则 + 既有调用点必须走共享规则 | 2026-12-20 新增 |
| `tests/test_factor_eval.py` | 因子评估口：RankIC（先取成对观测再排名）、中性化、分组收益、前视/噪声/行业三类合成因子自检 | 2026-12-20 新增 |
| `tests/test_factor_engine.py` | 因子引擎：截断不变性（无未来函数）、落盘值核对、更新只追加新日期 | 2026-12-20 新增 |
| `tests/test_store_factor.py::TestFactorFrame` | FactorFrame 宽表契约：按单元格 upsert、拒绝 MultiIndex、缺列不抹数据 | 2026-12-20 新增 |
| `tests/test_valuation_fields.py` | 股息率/市值四字段：字段贯通、只补空值、可重复执行、深估策略读取真实股息率 | 2026-12-20 新增 |
| `tests/test_macro_extra.py` | 信用利差 / LPR / SHIBOR：构建、按年分段抓取、空表告警、带信息量保护的整表覆盖 | 2026-12-20 新增 |
| `tests/test_analyst_domain.py` | 分析师预期域：长表去重、一致预期、覆盖数按机构去重、限频休眠 | 2026-12-20 新增 |
| `tests/test_finstmt.py` | 财务原始科目：多版本共存、时点读取不泄露更正公告、单季化/资本开支率/自由现金流、按披露日历断点续跑、命令行 | 2026-12-20 新增 |
| `tests/test_macro_liquidity.py` | 流动性与信用状态快照：历史分位、极端标记、`as_of` 回看；**接入前后 regime 四个字段逐字段一致** | 2026-12-20 新增 |
| `tests/test_fundamental_freshness.py` | 财务比率库新鲜度：应披露报告期的日期边界、按达标比例判定、空目录判为过期；`data-status` / 分析工具 / 扫描器三处共用同一判定；下载器登录失败即中止、更新窗口从应披露报告期起算、接口报错计数告警 | 2026-12-20 新增 |

> 2026-12-20 新增的上述 11 个文件合计 **205 passed**（panel 18 / symbols 34 / factor_eval 20 / factor_engine 26 / store_factor::TestFactorFrame 11 / valuation_fields 8 / macro_extra 18 / analyst_domain 15 / finstmt 30 / macro_liquidity 10 / fundamental_freshness 15）。
| **`tests/test_decision_log_enhanced.py`** | **L3 阶段三决策日志增强 + 节点审计（OB-R1/OB-R5）** | **✅ 9 passed** |
| **`tests/test_analysis.py`** | **A2 辅助分析聚合（技术面/资金流/基本面 P0 + 推送/看板格式化，阶段C新增）** | **✅ 14 passed** |
| **`tests/test_scanner_filters.py`** | **S4 扫描过滤（北交所/新股/ST/成交额 GAP-02/03/04）** | **✅ 9 passed** |
| **`tests/test_smart_money.py`** | **资金主体识别与跨期画像（席位身份/画像/北向 streak/合力分歧/盘前龙虎榜扫描/archive/tools，2026-09 新增）** | **✅ 33 passed** |
| **`tests/test_seat_profiler.py`** | **席位字典（xlsx 硬标签导入/四特征/聚类纯度门槛/字典构建/快照/深度行为画像/classify 接入，2026-09 新增）** | **✅ 8 passed** |
| **`tests/test_capital_profiler.py`** | **资金画像 Phase1（已判定/S1停牌/S3缺席/S4矛盾/feedback/回购/席位×主力/事件流/level 占位/文本）** | **✅ 15 passed** |
| **`tests/test_downloader_events.py`** | **events 下载器（repurchase 回购解析/区间过滤 + E2 按日期批量：事件构造/分段/聚合/派发，2026-09 新增，2026-10 扩充）** | **✅ 13 passed** |
| **`tests/test_downloader_moneyflow.py`** | **moneyflow `stock`/`margin` 按 `trade_date` 批量更新（分组落盘：stock 带 code / margin 不带；缺失日拉取、已最新跳过、陈旧文件排除、空库转 init，2026-10 新增）** | **✅ 12 passed** |
| **`tests/test_sector_aggregator.py`** | **Phase2 板块/ETF 聚合与画像（成员映射/龙虎榜聚合/ETF申赎/板块画像/--fetch，2026-09 新增）** | **✅ 8 passed** |

### 2.1 分层决策测试覆盖（2026-06-11 新增）

`tests/test_macro_regime.py` 对应 `docs/requirements.md` 第八章测试需求（NT-L1-01~04）：

| 测试类 | 测试用例 | 覆盖需求 | 状态 |
|---|---|---|---|
| `TestMacroRegimeOutput` | `test_evaluate_market_condition_structure` | L1-R1 结构化输出 | ✅ 通过 |
| | `test_regime_defensive_scenario` | L1-R2 防御模式映射 | ✅ 通过 |
| | `test_regime_aggressive_scenario` | L1-R2 进攻模式映射 | ✅ 通过 |
| | `test_regime_volatile_by_vix_std` | L1-R2 volatile（VIX 20日标准差>5） | ✅ 通过 |
| | `test_regime_crisis_by_index_drop` | L1-R2 crisis（A股单日跌幅>5%） | ✅ 通过 |
| `TestStrategySelection` | `test_select_strategies_defensive` | L3-R1 策略选择 | ✅ 通过 |
| | `test_select_strategies_aggressive` | L3-R1 策略选择 | ✅ 通过 |
| | `test_route_after_macro_logic` | L1-R4 条件边路由 | ✅ 通过 |
| `TestDecisionContext` | `test_decision_context_structure` | L1-R3 数据契约 | ✅ 通过 |
| | `test_workflow_state_extension` | AC10 向后兼容 | ✅ 通过 |
| `TestDecisionLogPersistence` | `test_log_result_structure` | OB-R1 日志结构 | ✅ 通过 |
| | `test_log_file_naming_convention` | 日志命名规范 | ✅ 通过 |
| `TestWorkflowIntegration` | `test_full_workflow_with_macro_regime` | L1-L3 贯通 | ⏭️ Skipped（需真实数据） |

### 2.2 L2 行业轮动测试覆盖（2026-06-11 阶段二新增）

`tests/test_industry_rotation.py` 对应 `docs/requirements.md` L2-R1~R4：

| 测试类 | 测试用例 | 覆盖需求 | 状态 |
|---|---|---|---|
| `TestIndustryRotationOutput` | `test_evaluate_industry_rotation_structure` | L2-R3 输出结构（申万代码） | ✅ 通过 |
| | `test_defensive_fewer_industries_than_aggressive` | L2-R3 行业池宽度随 risk_mode | ✅ 通过 |
| | `test_high_inflow_industries_ranked_first` | L2-R2 资金流评分排名 | ✅ 通过 |
| | `test_empty_data_returns_empty_pool` | L2-R3 数据缺失容错（退化全市场） | ✅ 通过 |
| `TestScannerIndustryFilter` | `test_get_filtered_stock_list_with_industry` | L2-R4 引擎层约束前置 | ✅ 通过 |
| | `test_industry_filter_none_keeps_all` | AC13 向后兼容（None=全市场） | ✅ 通过 |
| | `test_scan_passes_industry_filter` | L2-R4 scan 透传 industry_filter | ✅ 通过 |
| `TestRunScanIndustryFilter` | `test_run_scan_accepts_industry_filter` | L2-R4 Tool 层透传 | ✅ 通过 |

**关键验证（真实数据）**：扫描标的池从 4951 只收窄到 1704 只（defensive 7 个行业，34.4%），证明约束在 `scanner._get_filtered_stock_list` 标的池构建阶段就生效，而非扫描后过滤。

### 2.3 阶段三：可靠性与可观测加固测试覆盖（2026-06-11 新增）

`tests/test_checkpoint_recovery.py` 对应 `docs/requirements.md` 8.8b 节（NT-L3-01~03）：

| 测试类 | 测试用例 | 覆盖需求 | 状态 |
|---|---|---|---|
| `TestCheckpointerFactory` | `test_make_checkpointer_sqlite_available` | OB-R4 SqliteSaver 创建 | ✅ 通过 |
| | `test_make_checkpointer_fallback_on_import_error` | AC15 降级 InMemorySaver | ✅ 通过 |
| | `test_make_checkpointer_none_returns_none` | OB-R4 None 不启用 | ✅ 通过 |
| `TestBuildWorkflowBackwardCompat` | `test_build_workflow_no_args` | AC14 无参向后兼容 | ✅ 通过 |
| | `test_build_workflow_checkpointer_none` | AC14 显式 None | ✅ 通过 |
| | `test_build_workflow_with_checkpointer` | OB-R4 注入 checkpointer | ✅ 通过 |
| `TestCheckpointRecovery` | `test_checkpoint_saves_state_between_invocations` | OB-R4 状态持久化 | ✅ 通过 |
| | `test_checkpoint_recovery_after_node_failure` | OB-R4 断点恢复（核心验收，mock 节点失败重试） | ✅ 通过 |
| `TestCheckpointStorageLocation` | `test_default_checkpoint_path_in_cache` | OB-R4 存储位置 | ✅ 通过 |

`tests/test_decision_log_enhanced.py` 对应 `docs/requirements.md` 8.8b 节（NT-L3-04~06）：

| 测试类 | 测试用例 | 覆盖需求 | 状态 |
|---|---|---|---|
| `TestIndustryScoresDetail` | `test_industry_scores_from_decision_context` | OB-R1 industry_scores 明细 | ✅ 通过 |
| | `test_industry_scores_fallback_empty` | OB-R1 空数据容错 | ✅ 通过 |
| `TestScanResultsSummary` | `test_scan_summary_by_industry_and_strategy` | OB-R1 by_industry/by_strategy | ✅ 通过 |
| | `test_scan_summary_empty_signals` | OB-R1 空信号容错 | ✅ 通过 |
| | `test_scan_summary_industry_join` | OB-R1 行业 join | ✅ 通过 |
| `TestNodeAudit` | `test_audit_helper_structure` | OB-R5 审计快照结构 | ✅ 通过 |
| | `test_audit_multiple_nodes` | OB-R5 多节点累积 | ✅ 通过 |
| | `test_audit_persisted_in_decision_log` | OB-R5 审计落盘 | ✅ 通过 |
| `TestDecisionLogFullIntegration` | `test_decision_log_schema_complete` | OB-R1 完整 schema | ✅ 通过 |

**关键设计说明**：
- checkpoint 持久化用 msgpack，pandas 产生的 numpy.float64 不可序列化，
  实现中用 `_to_native()` 在状态入 state 前递归转换（L2 行业权重、扫描结果、宏观指标）
- `test_checkpoint_recovery_after_node_failure` 用 monkeypatch 让 check_data_node
  首次抛异常、第二次成功，验证相同 thread_id 重跑能恢复（该用例会跑一次真实扫描，约 50s）

---

## 三、覆盖缺口

以需求编号为主的完整覆盖缺口分析见 `docs/traceability.md` 第四节，包含：
- **GAP-01~18**：Phase 1 验收前必须补充（4.1 节）
- **GAP-19~30**：建议在 Phase 1 稳定后补充（4.2 节）
- 不需要自动化测试的需求列表（4.3 节）

以下按模块维度补充开发视角的缺口描述，与 traceability.md 互为补充：

### 3.1 策略层（对应 GAP-02/03/04 及 traceability.md S2/S4 相关）

**strategies/builtin/etf_momentum.py**
- ETFMomentumStrategy 信号生成（WATCH/SELL）
- 动量计算正确性，数据不足时返回空列表

**engine/scanner.py**
- 信号合并逻辑（同标的同方向取最高分、原因拼接）→ 对应 UT-MG-01~03
- `_get_filtered_stock_list` 北交所/新股过滤 → 对应 GAP-02/GAP-03 ✅
- 成交额低于阈值过滤 → 对应 GAP-04 ✅（`tests/test_scanner_filters.py::TestAmountFilter`）

**signals/manager.py**
- 同一天多次 `save_signals` 的行为需明确（覆盖 vs 追加）

### 3.2 数据层（对应 GAP-11~18 及 traceability.md DS/DR 相关）

**data/downloader.py**
- `_is_trading_day` 节假日判断（当前只排除周末）→ 对应 ST-CA-01/02
- 断点续传逻辑：`force=True` 时覆盖 → 对应 UT-DS-04/05

**data/store_*.py（各扩展域）**
- `store_meta / store_fundamental / store_factor / store_macro / store_tushare` 的 save/load 往返一致性 → 对应 UT-DS-01~08
- margin（D7）字段结构验证 → 对应 GAP-12/13

### 3.3 Agent Tool Layer（已建设，`tests/test_agent_tools.py`，对应 GAP-28）

**agent_tools/data_tools.py**
- `check_data_freshness` 返回结构（`domains` / `stale` 字段）
- `update_domain` 非法域校验 + 7 域路由（mock downloader）+ 异常捕获 `success=False`
- `get_active_event_windows` E1 窗口边界 + `days_to_event` 计算
- `check_reduce_window` RC7 减持窗口期 + holder/end_date 回填
- `query_kline` 摘要结构（末3行 sample、NaN→None）+ 无数据分支
- `validate_data` 非 market 域拒绝、空数据标记、干净数据通过

**agent_tools/strategy_tools.py**
- `run_scan` 返回结构与 Signal 字段一致性
- `run_backtest` 参数透传正确性
- `list_strategies` 契约（key/name/description/version/requires_bars，无 market_condition）→ `TestListStrategiesContract` ✅

**agent_tools/trade_tools.py**
- `filter_signals_by_risk` 过滤逻辑
- `generate_orders` 金额计算、`total_amount` 返回、券商预留字段（broker_order_id/filled_*）→ 对应 GAP-29 ✅（`TestGenerateOrdersContract`/`TestRealTradeOrderBrokerFields`）
- `get_pending_orders` / `cancel_order` / `confirm_order` 生命周期封装

---

## 四、关键测试用例模板

### 4.1 策略测试 mock 数据构造

```python
import pandas as pd
import numpy as np

def make_df(n=100, trend="up") -> pd.DataFrame:
    """构造标准测试 DataFrame，含股票所有字段"""
    dates = pd.date_range("2024-01-02", periods=n, freq="B")
    if trend == "up":
        close = np.linspace(10, 15, n) + np.random.randn(n) * 0.1
    elif trend == "down":
        close = np.linspace(15, 10, n) + np.random.randn(n) * 0.1
    else:
        close = np.ones(n) * 10 + np.random.randn(n) * 0.3

    return pd.DataFrame({
        "date":         dates,
        "open":         close * 0.99,
        "high":         close * 1.01,
        "low":          close * 0.98,
        "close":        close,
        "preclose":     np.roll(close, 1),
        "volume":       np.random.randint(1_000_000, 10_000_000, n).astype(float),
        "amount":       close * np.random.randint(1_000_000, 10_000_000, n),
        "turn":         np.random.uniform(0.5, 5.0, n),
        "trade_status": "1",
        "pct_chg":      np.random.uniform(-5, 5, n),
        "pe_ttm":       np.random.uniform(10, 50, n),
        "pb_mrq":       np.random.uniform(1, 5, n),
        "ps_ttm":       np.random.uniform(1, 10, n),
        "pcf_ttm":      np.random.uniform(5, 30, n),
        "is_st":        "0",
    })
```

### 4.2 store 测试 fixture

```python
import pytest

@pytest.fixture
def tmp_store(tmp_path, monkeypatch):
    """将 store 的数据目录重定向到临时目录，避免污染真实数据"""
    import data.store as store
    monkeypatch.setattr(store, "DATA_DIR", tmp_path / "market")
    return store
```

### 4.3 Tool Layer 测试模式

```python
from unittest.mock import patch

def test_check_data_freshness_stale():
    """数据落后时 stale 列表非空（对应 IT-DF-02）"""
    with patch("agent_tools.data_tools.store") as mock_store:
        mock_store.last_date.return_value = "2026-05-20"  # 模拟落后8天
        result = check_data_freshness()
    assert result["success"] is True
    assert "market/stock" in result["stale"]

def test_update_domain_failure():
    """downloader 抛异常时返回 success=False（对应 GAP-28）"""
    with patch("agent_tools.data_tools.KlineDownloader") as mock_dl:
        mock_dl.return_value.update_db.side_effect = RuntimeError("网络超时")
        result = update_domain("market")
    assert result["success"] is False
    assert "网络超时" in result["error"]
```

---

## 五、运行规范

### 5.1 运行测试

```bash
cd /home/wz/alpha量化
source venv/bin/activate

# L1+L2：每次 commit 前运行
pytest tests/ -v

# 回测体系重点回归（更快）
pytest tests/test_execution.py tests/test_pit_data.py tests/test_fast_backtest.py \
    tests/test_portfolio.py tests/test_walkforward.py tests/test_backtest.py \
    tests/test_strategies.py tests/test_l3b_strategies.py tests/test_scanner.py -q

# 带覆盖率报告
pytest tests/ -v --cov=. --cov-report=term-missing \
    --cov-omit="venv/*,data/market/*,data/fundamental/*"

# 只运行某个模块
pytest tests/test_strategies.py -v

# 只运行某个用例
pytest tests/test_strategies.py::TestMACross::test_buy_signal -v

# L3：重大变更后手动触发（含真实数据源访问，需激活环境变量）
pytest tests/integration/ -v --timeout=30
```

### 5.2 安装测试依赖

```bash
pip install pytest pytest-cov pytest-timeout
```

### 5.3 CI 建议

当前无 CI。每次 `git push` 前建议运行：

```bash
venv/bin/python3 -m pytest tests/ -q --tb=short
# 回测体系专项（含快速回测/组合/walk-forward）
bash scripts/research_checks.sh
```

### 5.4 不测什么

- `DataFetcher` 的真实网络请求（用 mock 替代）
- `Notifier` 的真实推送（用 mock 替代）
- `downloader_*.py` 的真实下载逻辑（用 mock 替代）
- LLM 的推理结果（不可重现，不纳入自动化测试）
- Web 看板的 HTML 渲染（手动验证）
- 辅助分析的"主观判断"部分（设计约定，见 `docs/traceability.md` 4.3 节）
