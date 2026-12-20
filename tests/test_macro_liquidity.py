"""
tests/test_macro_liquidity.py — 流动性与信用状态快照接入消费端（docs/data.md 2.5「消费端」）

验收核心：新增数据不得改变既有 regime 标签的四个字段。
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import agents.macro_liquidity as ml  # noqa: E402


def _series(values, start="2023-01-02", freq="B"):
    return pd.Series(values, index=pd.date_range(start, periods=len(values), freq=freq), dtype=float)


class TestSnapshot:
    def test_missing_data_returns_none_not_error(self, monkeypatch):
        monkeypatch.setattr(ml, "load_macro", lambda t: None)
        assert ml.liquidity_credit_snapshot() is None

    def test_percentile_and_change(self, monkeypatch):
        # 300 个交易日平缓上行：当前值处于历史最高分位，20 日变化为正
        cs = pd.DataFrame({"spread_aaa_3y": np.linspace(0.3, 0.9, 300)}, index=_series([0] * 300).index)
        monkeypatch.setattr(ml, "load_macro", lambda t: cs if t == "credit_spread" else None)
        out = ml.liquidity_credit_snapshot()
        r = out["credit_spread_3y"]
        assert r["level"] == pytest.approx(0.9)
        assert r["pct_3y"] == pytest.approx(1.0)
        assert r["chg_20d_bp"] == pytest.approx((0.9 - np.linspace(0.3, 0.9, 300)[-21]) * 100, abs=0.01)
        assert out["as_of"] == "2024-02-23"                              # 快照日期 = 数据最后日期
        assert "credit_spread_high" in out["flags"]

    def test_insufficient_history_gives_none_percentile(self, monkeypatch):
        cs = pd.DataFrame({"spread_aaa_3y": [0.5] * 60}, index=_series([0] * 60).index)
        monkeypatch.setattr(ml, "load_macro", lambda t: cs if t == "credit_spread" else None)
        out = ml.liquidity_credit_snapshot()
        assert out["credit_spread_3y"]["pct_3y"] is None
        assert out["credit_spread_3y"]["level"] == pytest.approx(0.5)
        assert out["flags"] == []                                        # 分位不可得时不给标记

    def test_low_spread_flag_and_neutral_middle(self, monkeypatch):
        v = np.r_[np.linspace(0.9, 0.3, 150), np.full(150, 0.35), np.linspace(0.35, 0.6, 150)]
        cs = pd.DataFrame({"spread_aaa_3y": v}, index=_series([0] * len(v)).index)
        monkeypatch.setattr(ml, "load_macro", lambda t: cs if t == "credit_spread" else None)
        assert "credit_spread_high" not in ml.liquidity_credit_snapshot()["flags"]
        v2 = np.full(450, 0.5); v2[-1] = 0.05
        cs2 = pd.DataFrame({"spread_aaa_3y": v2}, index=_series([0] * 450).index)
        monkeypatch.setattr(ml, "load_macro", lambda t: cs2 if t == "credit_spread" else None)
        assert "credit_spread_low" in ml.liquidity_credit_snapshot()["flags"]

    def test_widening_fast_flag_uses_change_percentile(self, monkeypatch):
        rng = np.random.default_rng(7)
        v = 0.5 + np.cumsum(rng.normal(0, 0.002, 500))
        idx = _series([0] * 500).index
        base = pd.DataFrame({"spread_aaa_3y": v}, index=idx)
        monkeypatch.setattr(ml, "load_macro", lambda t: base if t == "credit_spread" else None)
        assert "credit_spread_widening_fast" not in ml.liquidity_credit_snapshot()["flags"]
        shocked = base.copy()
        shocked.iloc[-1, 0] = shocked.iloc[-2, 0] + 0.40                 # 单日跳升 40bp
        monkeypatch.setattr(ml, "load_macro", lambda t: shocked if t == "credit_spread" else None)
        out = ml.liquidity_credit_snapshot()
        assert "credit_spread_widening_fast" in out["flags"]
        assert out["credit_spread_3y"]["chg_20d_pct"] == pytest.approx(1.0)

    def test_shibor_and_term_spread(self, monkeypatch):
        idx = _series([0] * 400).index
        v3m = np.r_[np.full(380, 1.3), np.linspace(1.3, 1.9, 20)]        # 长期平稳，最近 20 日陡升
        sh = pd.DataFrame({"on": np.full(400, 1.2), "3m": v3m}, index=idx)
        monkeypatch.setattr(ml, "load_macro", lambda t: sh if t == "shibor" else None)
        out = ml.liquidity_credit_snapshot()
        assert set(out) >= {"shibor_3m", "shibor_term_spread_3m_on"}
        assert out["shibor_3m"]["level"] == pytest.approx(1.9)
        assert "shibor_rising_fast" in out["flags"]
        # 3M − 隔夜：期限利差走阔到历史极值
        assert out["shibor_term_spread_3m_on"]["level"] == pytest.approx(0.7)

    def test_lpr_change_detection(self, monkeypatch):
        idx = pd.DatetimeIndex(["2026-05-20", "2026-06-22", "2026-07-20", "2026-08-20",
                                "2026-09-21", "2026-10-20", "2026-11-20"])
        lpr = pd.DataFrame({"lpr_1y": [3.1, 3.0, 3.0, 3.0, 3.0, 3.0, 3.0],
                             "lpr_5y": [3.6, 3.5, 3.5, 3.5, 3.5, 3.5, 3.5]}, index=idx)
        monkeypatch.setattr(ml, "load_macro", lambda t: lpr if t == "lpr" else None)
        out = ml.liquidity_credit_snapshot(as_of="2026-11-20")
        assert out["lpr"]["last_change_date"] == "2026-06-22"
        assert out["lpr"]["direction"] == "cut"
        assert "lpr_cut_recent" not in out["flags"]                      # 距今 151 天，不算「近期」
        out2 = ml.liquidity_credit_snapshot(as_of="2026-08-10")
        assert "lpr_cut_recent" in out2["flags"] and out2["lpr"]["days_since_change"] == 49
        hike = lpr.copy(); hike.iloc[-1] = [3.1, 3.6]
        monkeypatch.setattr(ml, "load_macro", lambda t: hike if t == "lpr" else None)
        assert "lpr_hike_recent" in ml.liquidity_credit_snapshot(as_of="2026-12-01")["flags"]

    def test_as_of_filters_future_rows(self, monkeypatch):
        idx = _series([0] * 300, "2023-01-02").index
        cs = pd.DataFrame({"spread_aaa_3y": np.linspace(0.3, 0.9, 300)}, index=idx)
        monkeypatch.setattr(ml, "load_macro", lambda t: cs if t == "credit_spread" else None)
        early = ml.liquidity_credit_snapshot(as_of="2023-05-31")
        assert early["as_of"] == "2023-05-31"
        assert early["credit_spread_3y"]["level"] < ml.liquidity_credit_snapshot()["credit_spread_3y"]["level"]
        assert early["credit_spread_3y"]["pct_3y"] is None                # 当时历史不足 120 个观测


class TestRegimeUnchanged:
    """新数据接入前后，regime 的四个字段必须逐字段一致。"""

    def _base_macro(self, key):
        return {"bond_yield": pd.DataFrame({"cn_10y": [1.7], "cn_spread_10y_2y": [0.4]},
                                            index=pd.DatetimeIndex(["2026-12-18"])),
                "pmi": pd.DataFrame({"制造业PMI": [50.5]}, index=pd.DatetimeIndex(["2026-11-30"])),
                "vix": pd.DataFrame({"close": [15.0]}, index=pd.DatetimeIndex(["2026-12-18"])),
                }.get(key)

    def _new_macro(self, key):
        if key == "credit_spread":
            return pd.DataFrame({"spread_aaa_3y": np.linspace(0.3, 1.2, 300)},
                                index=_series([0] * 300).index)        # 极端走阔
        if key == "shibor":
            idx = _series([0] * 300).index
            return pd.DataFrame({"on": 1.2, "3m": np.r_[np.full(280, 1.3), np.linspace(1.3, 4.0, 20)]}, index=idx)
        if key == "lpr":
            return pd.DataFrame({"lpr_1y": [3.5, 3.0], "lpr_5y": [4.0, 3.5]},
                                index=pd.DatetimeIndex(["2026-10-20", "2026-11-20"]))
        return self._base_macro(key)

    def test_four_fields_identical_with_and_without_new_data(self, monkeypatch):
        import agents.strategy_agent as sa
        case = self
        # 对照：同一份基础宏观数据，唯一差别是有无新增三类
        monkeypatch.setattr("data.store_macro.load", lambda *a, **k: case._base_macro(a[0] if a else k.get("data_type")))
        monkeypatch.setattr("data.store.load", lambda *a, **k: None)
        before = sa.evaluate_market_condition()
        monkeypatch.setattr("data.store_macro.load", lambda *a, **k: case._new_macro(a[0] if a else k.get("data_type")))
        after = sa.evaluate_market_condition()

        for f in ("regime", "risk_mode", "confidence", "trigger_reason"):
            assert after[f] == before[f], f
        assert "liquidity_credit" not in before["indicators"]
        assert after["indicators"]["liquidity_credit"]["flags"]           # 新数据确实被读取
        assert {"credit_spread_high", "shibor_rising_fast"} <= set(after["indicators"]["liquidity_credit"]["flags"])

    def test_no_key_when_data_absent(self, monkeypatch):
        import agents.strategy_agent as sa
        monkeypatch.setattr("data.store_macro.load", lambda *a, **k: self._base_macro(a[0] if a else k.get("data_type")))
        out = sa.evaluate_market_condition()
        assert "liquidity_credit" not in out["indicators"]
        assert out["regime"] == "balanced"
