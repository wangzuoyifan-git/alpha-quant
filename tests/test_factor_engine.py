"""
tests/test_factor_engine.py — 因子引擎单元测试（docs/data.md 2.4「因子引擎」）

验证：公式正确、不使用未来数据（截断不变性）、
init/update 落盘契约、动量窗口敏感性工具。
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import data.store_factor as sfact  # noqa: E402
import research.panel as panel_mod  # noqa: E402
from data import factor_spec as fs  # noqa: E402
from data.downloader_factor import FactorDownloader  # noqa: E402

FIELDS = panel_mod.DEFAULT_FIELDS


def _market(n_dates=160, n_codes=12, seed=0):
    """合成行情：确定性的上涨/下跌/震荡序列 + 随机噪声"""
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2025-01-01", periods=n_dates)
    codes = [f"{i:06d}" for i in range(1, n_codes + 1)]
    drift = np.linspace(-0.001, 0.001, n_codes)
    ret = pd.DataFrame(rng.normal(0, 0.02, (n_dates, n_codes)), index=idx, columns=codes) + drift
    close = pd.DataFrame(100 * np.exp(np.log1p(ret).cumsum(axis=0)), index=idx, columns=codes)
    # 第 0 只股票在第 100~104 日停牌（整行缺失，面板加载后 close 向前填充）
    close.iloc[100:105, 0] = np.nan
    amount = pd.DataFrame(rng.uniform(5e7, 5e8, (n_dates, n_codes)), index=idx, columns=codes)
    amount.iloc[100:105, 0] = np.nan
    turn = pd.DataFrame(rng.uniform(0.5, 3.0, (n_dates, n_codes)), index=idx, columns=codes)
    turn.iloc[100:105, 0] = np.nan
    return {"idx": idx, "codes": codes, "close": close, "amount": amount, "turn": turn, "rng": rng}


def _panel(m, end=None):
    """按 panel.py 的停牌口径手工构造 Panel（close 向前填充、amount/turn 置 0）"""
    c = m["close"].ffill()
    if end is not None:
        c = c.iloc[: end + 1]
    a = m["amount"].reindex(c.index).fillna(0).astype("float32")
    t = m["turn"].reindex(c.index).astype("float32")        # 换手率缺失保持 NaN（不填 0）
    p = panel_mod.Panel(dates=c.index, codes=list(c.columns), data={
        "close": c.astype("float32"), "amount": a, "turn": t,
    })
    return p


class TestRegistry:
    def test_specs_are_complete(self):
        for name, spec in fs.FACTOR_SPECS.items():
            assert spec.name == name
            assert spec.category
            assert spec.lookback >= 1
            assert spec.description
            assert callable(spec.func)

    def test_first_batch_names(self):
        assert set(fs.FACTOR_SPECS) == {
            "mom_20", "mom_60", "mom_120", "rev_1", "rev_5",
            "vol_20", "vol_60", "turn_mean_20", "turn_ratio_5_60", "amihud_20",
        }

    def test_output_shape(self):
        m = _market()
        p = _panel(m)
        for name, spec in fs.FACTOR_SPECS.items():
            out = spec.func(p)
            assert list(out.index) == list(p.dates), name
            assert list(out.columns) == p.codes, name
            assert not np.isinf(out.to_numpy()).any(), f"{name} 含 inf"
            assert out.notna().any().any(), f"{name} 全为空"


class TestFormulas:
    def _p(self):
        return _panel(_market())

    def test_momentum(self):
        p = self._p()
        out = fs.FACTOR_SPECS["mom_20"].func(p)
        expected = p["close"] / p["close"].shift(20) - 1
        assert np.allclose(out.iloc[25:].values, expected.iloc[25:].values)

    def test_reversal(self):
        p = self._p()
        out = fs.FACTOR_SPECS["rev_5"].func(p)
        expected = p["close"].shift(5) / p["close"] - 1
        assert np.allclose(out.iloc[25:].values, expected.iloc[25:].values)
        # 近期下跌（幅度明显，排除 float32 舍入）→ 反转因子为正
        c = p["close"]
        raw = c.shift(5) / c - 1
        fell = raw > 1e-4
        assert out[fell].stack().dropna().gt(0).all()   # 所有生效位置都为正

    def test_volatility(self):
        p = self._p()
        lr = np.log(p["close"] / p["close"].shift(1))
        expected = lr.rolling(20).std()
        out = fs.FACTOR_SPECS["vol_20"].func(p)
        assert np.allclose(out.iloc[25:].values, expected.iloc[25:].values)

    def test_turnover(self):
        p = self._p()
        out = fs.FACTOR_SPECS["turn_mean_20"].func(p)
        rest = p.codes[1:]                                   # 第 0 只在窗口内有停牌，单独验证
        assert np.allclose(out.iloc[25:][rest].values, p["turn"].rolling(20).mean().iloc[25:][rest].values)
        # 停牌日换手率为空：滚动均值只用有数据的交易日，不会因缺失而全部变空
        assert out.iloc[105:110, 0].notna().all()

    def test_amihud_excludes_zero_amount(self):
        p = self._p()
        ret = p["close"] / p["close"].shift(1) - 1
        ratio = (ret.abs() / p["amount"].replace(0, np.nan)) * 1e9
        expected = ratio.rolling(20, min_periods=1).mean()
        out = fs.FACTOR_SPECS["amihud_20"].func(p)
        assert np.allclose(out.iloc[25:].values, expected.iloc[25:].values)
        assert not np.isinf(out.to_numpy()).any()

    def test_missing_turnover_does_not_fabricate_value(self):
        """换手率数据缺失（非停牌）时因子应为 NaN，不得得到 -1.0 之类的假值"""
        m = _market()
        m["turn"].iloc[0:30, 0] = np.nan                 # 第 0 只股票前 30 日换手率缺失
        p = _panel(m)
        ratio = fs.FACTOR_SPECS["turn_ratio_5_60"].func(p)
        mean20 = fs.FACTOR_SPECS["turn_mean_20"].func(p)
        assert np.isnan(ratio.iloc[:15, 0]).all()
        assert (ratio.iloc[:15, 0] != -1.0).all()
        assert np.isnan(mean20.iloc[:15, 0]).all()
        # 其他股票不受影响
        assert mean20.iloc[30:, 1].notna().all()


class TestNoLookahead:
    @pytest.mark.parametrize("name", sorted(fs.FACTOR_SPECS))
    def test_truncation_invariance(self, name):
        """用截至 T 的数据算出的 ≤T 的值，必须与用全量数据算出的 ≤T 的值完全相同"""
        m = _market()
        full = fs.FACTOR_SPECS[name].func(_panel(m))
        T = 120
        cut = fs.FACTOR_SPECS[name].func(_panel(m, end=T))
        pd.testing.assert_frame_equal(full.iloc[: T + 1], cut, check_names=False)

    def test_all_factors_at_once(self):
        m = _market()
        full = fs.compute_all(_panel(m))
        cut = fs.compute_all(_panel(m, end=90))
        for k in cut:
            pd.testing.assert_frame_equal(full[k].iloc[:91], cut[k], check_names=False)


class TestDownloader:
    @pytest.fixture
    def env(self, tmp_path, monkeypatch):
        base = tmp_path / "market"
        cache = tmp_path / "cache"
        for sub in ("cn/stock", "meta"):
            (base / sub).mkdir(parents=True)
        cache.mkdir()
        m = _market()
        for j, code in enumerate(m["codes"]):
            pd.DataFrame({
                "open": m["close"].iloc[:, j], "high": m["close"].iloc[:, j], "low": m["close"].iloc[:, j],
                "close": m["close"].iloc[:, j], "volume": 1e6, "amount": m["amount"].iloc[:, j],
                "is_st": 0, "pe_ttm": 10.0, "pb_mrq": 1.0, "pct_chg": 0.0, "turn": m["turn"].iloc[:, j],
            }, index=m["idx"]).to_parquet(base / f"cn/stock/{code}.parquet")
        cal = pd.DataFrame({"is_trading": 1}, index=m["idx"])
        cal.to_parquet(base / "meta/calendar.parquet")
        monkeypatch.setattr(panel_mod, "BASE_DIR", base)
        monkeypatch.setattr(panel_mod, "CACHE_DIR", cache)
        fdir = tmp_path / "factor"
        monkeypatch.setattr(sfact, "BASE_DIR", fdir)
        return {"m": m, "base": base, "factor": fdir, "cache": cache}

    def test_init_creates_one_wide_file_per_factor(self, env):
        FactorDownloader().init_db()
        names = sorted(p.stem for p in env["factor"].glob("*.parquet"))
        assert names == sorted(fs.FACTOR_SPECS)
        n_dates = len(env["m"]["idx"])
        for name in fs.FACTOR_SPECS:
            df = sfact.load(name)
            assert df.shape == (n_dates, len(env["m"]["codes"]))
            assert isinstance(df.index, pd.DatetimeIndex)

    def test_values_match_direct_computation(self, env):
        """落盘值 == 独立计算值（抽样逐格核对）"""
        FactorDownloader().init_db()
        p = _panel(env["m"])
        for name in ("mom_60", "amihud_20", "turn_ratio_5_60"):
            direct = fs.FACTOR_SPECS[name].func(p)
            stored = sfact.load(name)
            for d in (150, 155, 159):
                for c in env["m"]["codes"][::4]:
                    assert stored.loc[p.dates[d], c] == pytest.approx(
                        direct.loc[p.dates[d], c], rel=1e-5, nan_ok=True), f"{name} {d} {c}"

    def test_update_appends_only_new_dates(self, env):
        """全量到 T0 → 截断数据到更早 → 推进数据到 T1：旧日期的值不变，新日期补齐"""
        dl = FactorDownloader()
        # 先只用前 130 日初始化
        for p in (env["base"] / "cn/stock").glob("*.parquet"):
            df = pd.read_parquet(p)
            df.iloc[:130].to_parquet(p)
        pd.DataFrame({"is_trading": 1}, index=env["m"]["idx"][:130]).to_parquet(
            env["base"] / "meta/calendar.parquet")
        dl.init_db()
        before = {k: sfact.load(k).copy() for k in fs.FACTOR_SPECS}

        # 数据推进到全部日期
        m = env["m"]
        for j, code in enumerate(m["codes"]):
            pd.DataFrame({
                "open": m["close"].iloc[:, j], "high": m["close"].iloc[:, j], "low": m["close"].iloc[:, j],
                "close": m["close"].iloc[:, j], "volume": 1e6, "amount": m["amount"].iloc[:, j],
                "is_st": 0, "pe_ttm": 10.0, "pb_mrq": 1.0, "pct_chg": 0.0, "turn": m["turn"].iloc[:, j],
            }, index=m["idx"]).to_parquet(env["base"] / f"cn/stock/{code}.parquet")
        pd.DataFrame({"is_trading": 1}, index=m["idx"]).to_parquet(env["base"] / "meta/calendar.parquet")
        dl.update_db()
        for k in fs.FACTOR_SPECS:
            after = sfact.load(k)
            assert len(after) == len(m["idx"]), k
            pd.testing.assert_frame_equal(after.iloc[:130], before[k], check_names=False)

    def test_update_without_init_falls_back_to_init(self, env):
        FactorDownloader().update_db()
        assert sorted(p.stem for p in env["factor"].glob("*.parquet")) == sorted(fs.FACTOR_SPECS)


class TestWindowSensitivity:
    def test_detects_large_swing(self):
        """急涨段：窗口起点差几天，动量结果差别很大 → 应被标记为不稳定

        末日为第 79 日。窗口 15 → 起点第 64 日（急涨之后，约 0%）；
        窗口 25 → 起点第 54 日（急涨之前，约 +30%）。
        """
        idx = pd.bdate_range("2025-01-01", periods=80)
        close = pd.Series(100.0, index=idx)
        close.iloc[57:61] = np.linspace(100, 130, 4)       # 第 57~60 日急涨 30%
        close.iloc[61:] = 130.0
        res = fs.momentum_window_sensitivity(close, n=20)
        assert res["swing"] > 0.05
        assert res["stable"] is False
        assert set(res["values"]) == {15, 18, 20, 22, 25}

    def test_stable_in_trend(self):
        idx = pd.bdate_range("2025-01-01", periods=80)
        close = pd.Series(100 * 1.001 ** np.arange(80), index=idx)
        res = fs.momentum_window_sensitivity(close, n=20)
        assert res["stable"] is True
