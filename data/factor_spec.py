"""
因子注册表（docs/data.md 2.4「因子引擎」）

每个因子是一个 FactorSpec：name / category / func(panel) -> 日期 x 代码宽表 / lookback / description。
func 只允许使用 panel 当日及之前的数据；不使用未来数据由 tests/test_factor_engine.py 的截断不变性保证。

新增因子：在下方「首批因子」处加一项并写进 FACTOR_SPECS，同时补充 tests/test_factor_engine.py。
上线前必须通过 research/factor_eval.py 评估（见 research/README.md）。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import numpy as np
import pandas as pd

# 因子计算需要的面板字段（close 为面板基准字段）
REQUIRED_FIELDS = ("close", "amount", "turn")


@dataclass(frozen=True)
class FactorSpec:
    name: str
    category: str
    func: Callable[..., pd.DataFrame]
    lookback: int          # 计算所需的历史长度（交易日），增量更新时用于说明回看范围
    description: str


def _ret(close: pd.DataFrame) -> pd.DataFrame:
    return close / close.shift(1) - 1


def momentum(n: int) -> Callable[..., pd.DataFrame]:
    def f(panel) -> pd.DataFrame:
        return panel["close"] / panel["close"].shift(n) - 1
    return f


def reversal(n: int) -> Callable[..., pd.DataFrame]:
    """越大表示最近 n 日跌幅越大（反转预期越强）"""
    def f(panel) -> pd.DataFrame:
        return panel["close"].shift(n) / panel["close"] - 1
    return f


def volatility(n: int) -> Callable[..., pd.DataFrame]:
    def f(panel) -> pd.DataFrame:
        close = panel["close"]
        lr = np.log(close / close.shift(1))
        return lr.rolling(n, min_periods=max(5, n // 2)).std()
    return f


def turn_mean(n: int) -> Callable[..., pd.DataFrame]:
    def f(panel) -> pd.DataFrame:
        return panel["turn"].rolling(n, min_periods=max(5, n // 2)).mean()
    return f


def _turn_ratio(panel) -> pd.DataFrame:
    t = panel["turn"]
    slow = t.rolling(60, min_periods=30).mean()
    return t.rolling(5).mean() / slow.replace(0, np.nan) - 1


def _amihud(panel, n: int = 20) -> pd.DataFrame:
    """Amihud 非流动性：|日收益| / 成交额（元）。成交额为 0 的日子（停牌）不计入。"""
    amount = panel["amount"].replace(0, np.nan)
    ratio = _ret(panel["close"]).abs() / amount * 1e9
    return ratio.rolling(n, min_periods=max(5, n // 2)).mean()


def _clean(df: pd.DataFrame) -> pd.DataFrame:
    """把 ±inf 置为 NaN，统一 float32。"""
    df = df.replace([np.inf, -np.inf], np.nan)
    return df.astype("float32")


def mom_20(panel): return _clean(momentum(20)(panel))
def mom_60(panel): return _clean(momentum(60)(panel))
def mom_120(panel): return _clean(momentum(120)(panel))
def rev_1(panel): return _clean(reversal(1)(panel))
def rev_5(panel): return _clean(reversal(5)(panel))
def vol_20(panel): return _clean(volatility(20)(panel))
def vol_60(panel): return _clean(volatility(60)(panel))
def turn_mean_20(panel): return _clean(turn_mean(20)(panel))
def turn_ratio_5_60(panel): return _clean(_turn_ratio(panel))
def amihud_20(panel): return _clean(_amihud(panel))


# ── 首批因子（全部日线可算，不需要 Level-2） ──────────────────────
FACTOR_SPECS: dict[str, FactorSpec] = {
    s.name: s for s in [
        FactorSpec("mom_20", "momentum", mom_20, 21, "20 日动量：close/close.shift(20)-1"),
        FactorSpec("mom_60", "momentum", mom_60, 61, "60 日动量"),
        FactorSpec("mom_120", "momentum", mom_120, 121, "120 日动量"),
        FactorSpec("rev_1", "reversal", rev_1, 2, "1 日反转：close.shift(1)/close-1"),
        FactorSpec("rev_5", "reversal", rev_5, 6, "5 日反转"),
        FactorSpec("vol_20", "volatility", vol_20, 21, "20 日已实现波动率（日对数收益标准差）"),
        FactorSpec("vol_60", "volatility", vol_60, 61, "60 日已实现波动率"),
        FactorSpec("turn_mean_20", "turnover", turn_mean_20, 20, "换手率 20 日均值"),
        FactorSpec("turn_ratio_5_60", "turnover", turn_ratio_5_60, 60, "换手率 5 日/60 日均值之比 - 1"),
        FactorSpec("amihud_20", "liquidity", amihud_20, 20, "Amihud 非流动性：mean(|r|/成交额)*1e9"),
    ]
}


def compute_all(panel, names: list[str] | None = None) -> dict[str, pd.DataFrame]:
    """批量计算因子。names 为 None 时计算全部注册因子。"""
    return {n: FACTOR_SPECS[n].func(panel) for n in (names or FACTOR_SPECS)}


def momentum_window_sensitivity(close: pd.Series, n: int = 20,
                                deltas: tuple = (-5, -2, 0, 2, 5)) -> dict:
    """动量窗口敏感性：比较 n±delta 各窗口下的动量，波动过大说明结果依赖窗口起点。

    返回 {"n": n, "values": {窗口: 动量}, "swing": max-min, "stable": swing <= 0.05}。
    规则来自用户既定纪律：窗口起点在急涨/急跌段时，n 日动量不得单独作为决策依据。
    """
    values = {n + d: float(close.iloc[-1] / close.iloc[-1 - (n + d)] - 1) for d in deltas}
    swing = max(values.values()) - min(values.values())
    return {"n": n, "values": values, "swing": swing, "stable": bool(swing <= 0.05)}
