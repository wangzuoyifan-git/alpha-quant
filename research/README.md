# research/ — 策略研究回测实验室

离线研究代码，不参与生产扫描。完整研究过程与结论见
[`docs/strategy_research.md`](../docs/strategy_research.md)。

## 快速复现

```bash
# 最终四腿组合（训练 / 样本外 / 全区间）
venv/bin/python3 -m research.combo --period all --cost 1

# 双倍成本压力测试
venv/bin/python3 -m research.combo --period all --cost 2

# 生成带图表的 PDF 总结（依赖 weasyprint + markdown）
venv/bin/python3 -m research.make_report_pdf
# -> docs/Alpha量化_策略回测总结_2026-10.pdf
```

首次运行会构建并缓存：

- `data/cache/research_panel_stock_*.npz`：全市场股票 OHLCV/估值矩阵
- `data/cache/research_panel_etf_*.npz`：ETF 矩阵
- `data/cache/research_mf.npz`：个股主力资金流
- `data/cache/research_fund_v2.npz`：point-in-time 财务矩阵

## 模块

| 文件 | 作用 |
|---|---|
| `panel.py` | 把本地 Parquet 读成 `日期 × 代码` 矩阵；ST/上市天数/成交额过滤 |
| `indicators.py` | 向量化 MA/ATR/ADX/RSI/MACD/布林 |
| `signals.py` | 内置策略规则的向量化版本（ma_cross / macd_rsi / breakout / ETF 动量） |
| `simulator.py` | 次日开盘成交、涨跌停、T+1、止损/移动止损/止盈、组合净值与指标 |
| `../backtest/fast.py` | 生产侧快速回测入口（`main.py backtest --fast`），复用本目录面板与信号 |
| `fundamental.py` | B1/B2/B3 的 point-in-time 月度组合回测 |
| `combo.py` | 最终四腿组合（Core/ETF/B1/B2 = 40/40/10/10） |
| `experiments.py` | 实验注册表：代码/数据/参数/指标写入 `experiments.jsonl` |
| `walkforward.py` | 3 折滚动 walk-forward（固定参数） |
| `platform.py` | 邻域参数稳定性检查（不选单点最优） |
| `flow.py` | 主力净流入矩阵（用于验证资金流过滤，最终未采用） |
| `factor_eval.py` | 因子评估口：IC/RankIC/ICIR、分位分组、行业市值中性化、相关性去重（见下） |

## 因子评估口（`factor_eval.py`，2026-12-20 新增）

**任何因子进入策略之前必须先过评估口**；评估口建在研究轨，与 `simulator.py` 同口径（理由见
`docs/optimization_handoff.md`：生产引擎的成交假设与研究轨不同，两者不应统一）。

```python
from research.factor_eval import forward_returns, ic_series, ic_summary, quantile_returns, neutralize, evaluate

fwd = forward_returns(panel["close"], horizon=20)          # 未来 h 日收益（close[t+h]/close[t]-1）
ic = ic_series(factor, fwd, method="rank")                # 逐日横截面 RankIC（成对完整观测）
neutralized = neutralize(factor, industry, log_mv)        # 逐日对行业哑变量 + 对数市值回归取残差
res = evaluate(factor, fwd)                                # IC 均值/ICIR/t、分组收益、单调性
```

口径约定：

1. **相关系数只用「因子与未来收益同时非空」的观测**；当日有效观测少于 `min_obs`（默认 30）时该日 IC 记为 NaN。
2. `RankIC` 为当日因子排名与未来收益排名的 Pearson 相关；`ICIR` 为 IC 均值 / IC 标准差 × √N 不适用，这里定义为
   均值 / 标准差（未年化）；`t_stat` = 均值 / (标准差 / √N)。
3. **中性化**：逐日把因子对 `[常数, 行业哑变量, 对数市值]` 做最小二乘回归，取残差；行业或市值缺失的标的当日记为 NaN。
4. **分组**：按当日因子值分位分 q 组（默认 5），报告各组未来收益的均值与 t 值；`q_top_minus_bottom` 为最高组减最低组。
5. **自检门槛（进入因子生产前的强制闸门）**：`python -m research.factor_eval --selftest` 用三个已知答案的合成因子验证评估口自身：

| 合成因子 | 期望 | 说明 |
|---|---|---|
| 未来收益本身（故意前视） | 平均 RankIC > 0.99 | 评估口能识别真实信号 |
| 纯随机噪声 | \|平均 RankIC\| < 0.03 | 评估口不虚报 |
| 纯行业信息（个股因子 = 所处行业的未来收益） | 原始 IC > 0.3，中性化后 \|IC\| < 0.02 | 中性化确实剔除了行业信息 |

   任一不达标即退出码非 0，**不得进入因子生产**（`downloader_factor`）。

> 局限（使用时必须知道）：IC 高不代表可交易——未扣除成本、未考虑涨跌停可买性；
> IC 对窗口敏感，因子在急涨急跌段的表现需做窗口敏感性检验；评估口不判断因果。

> 注意：`simulator.py` 是研究口径，不等同于生产 `backtest/engine.py`。两者结论差异
> 主要来自“信号日收盘买入 vs 次日开盘买入”和“涨停是否可买”，详见研究文档第 1、4 节。
> 生产侧快速入口为 `python main.py backtest --fast`；多 sleeve 为
> `python main.py portfolio-backtest`；walk-forward / 参数平台为
> `python main.py walkforward`、`python main.py platform-check`。

## 面板契约（`panel.py`，2026-12-20 制定 / 2026-12-22 补充复权口径标记）

`load_panel(start="2024-01-02", end=None, asset_type="stock", fields=None, use_cache=True)`

1. **`end=None` 表示「本地数据的最新交易日」**（此前默认值硬编码为 `2026-10-26`，已过期且不报错）。
   显式传入 `end` 时按原语义截断，用于复现历史实验。
2. **缓存自动失效**：缓存文件名为 `research_panel_{asset}_{start}_{end}.npz`，`end` 为实际解析到的日期。
   本地最新交易日推进后，同一 `(asset, start)` 的旧自动缓存被新缓存替换（不累积、不占磁盘）；显式 `end` 的缓存不受影响。
   `experiments.py` 的数据快照仍从文件名读取面板截止日。
3. **字段可配置**：`fields=None` 使用 `DEFAULT_FIELDS`（在原 10 个字段上增加 `turn` / `ps_ttm` / `pcf_ttm`）。
   本地 K 线缺少某字段时，该字段为全 NaN 矩阵而不是报错。缓存缺少所请求的字段时自动重建。
4. **缓存文件不再依赖 `allow_pickle`**（代码列表以定长字符串数组保存）。
5. 停牌日处理：`close/high/low` 向前填充，`amount/volume` 置 0；**`turn` 不填充**——换手率缺失有两种来源：
   停牌日（整行缺失）与「正常交易但换手率字段缺失」（实测 603690 有 9 个交易日如此）。
   填 0 会把后者当成「零换手」，制造出假的因子值（实测曾使 `turn_ratio_5_60` 出现 −1.0），
   因此保持 NaN，由因子的滚动函数按 `min_periods` 跳过。`pct_chg` 同样不填充
   （与已发布研究结论口径一致，修改前须重跑 `research/walkforward.py` 验证）。
6. **因子窗口按交易日历计算**：某日因子值由「该日往前第 n 个交易日」的数据算出，停牌日价格沿用前值。
   用单只标的「有成交的行」重算会得到不同结果（窗口内有停牌时），两者口径不同，`factor_report.pit_check` 已按日历口径对齐。
7. 北交所（`4`/`8` 开头）仍被排除，与生产扫描过滤一致。
8. **缓存记录复权口径标记**（2026-12-22）：缓存 meta 的 `adj` 字段记录生成时的价格口径
   `PRICE_BASIS`（当前 `hfq:v1`）。口径标记不一致（如旧缓存无该字段，或以后改口径递增版本）时缓存自动失效重建，
   不再复用旧价——2026-12-22 ETF 前复权→后复权迁移后曾出现缓存仍存前复权价（159516 缓存的 close 仍为 0.573，
   当时后复权应为 2.291）。**以后数据口径变更（复权方式、价格单位等）只需递增 `PRICE_BASIS` 的版本号，所有旧缓存自动失效。**
