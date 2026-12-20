"""
tests/test_factor_eval.py — 因子评估口单元测试（research/README.md「因子评估口」）

两层验证：
1. 数值正确性：逐日相关系数与 scipy.stats 对照、中性化残差与回归元正交、前视收益对齐。
2. 已知答案的合成因子：前视因子 IC≈1 / 噪声 IC≈0 / 行业哑变量中性化后 IC≈0。
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from scipy import stats as sps

sys.path.insert(0, str(Path(__file__).parent.parent))

from research import factor_eval as fe  # noqa: E402


def _world(seed=0, n_dates=400, n_codes=300, n_ind=5, industry_effect=0.01):
    """合成市场：个股收益 = 噪声 + 行业效应；行业归属与对数市值随机"""
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2025-01-01", periods=n_dates)
    codes = [f"{i:06d}" for i in range(n_codes)]
    ind = pd.Series(rng.integers(0, n_ind, n_codes), index=codes)
    ind_ret = rng.normal(0, industry_effect, (n_dates, n_ind))
    ret = pd.DataFrame(rng.normal(0, 0.02, (n_dates, n_codes)), index=idx, columns=codes)
    ret = ret + ind_ret[:, ind.values]
    close = 100 * np.exp(np.log1p(ret).cumsum(axis=0))
    log_mv = pd.DataFrame(rng.normal(4.0, 0.8, (n_dates, n_codes)), index=idx, columns=codes)
    return {"close": close, "ret": ret, "industry": ind, "log_mv": log_mv, "rng": rng}


class TestForwardReturns:
    def test_alignment(self):
        w = _world(n_dates=30)
        fwd = fe.forward_returns(w["close"], horizon=5)
        c = w["close"]
        t = c.index[10]
        expected = c.iloc[15] / c.iloc[10] - 1
        assert np.allclose(fwd.loc[t].values, expected.values)
        assert fwd.iloc[-1].isna().all()            # 末尾不足 h 日 → NaN
        assert fwd.iloc[-6].notna().all()           # 倒数第 h+1 日仍有值

    def test_horizon_one_equals_next_return(self):
        w = _world(n_dates=30)
        fwd1 = fe.forward_returns(w["close"], horizon=1)
        nxt = w["close"].shift(-1) / w["close"] - 1
        assert np.allclose(fwd1.iloc[:-1].values, nxt.iloc[:-1].values)


class TestICNumerics:
    @pytest.mark.parametrize("method", ["raw", "rank"])
    def test_matches_scipy(self, method):
        w = _world(n_dates=15, n_codes=80)
        rng = w["rng"]
        f = pd.DataFrame(rng.normal(size=(15, 80)), index=w["close"].index, columns=w["close"].columns)
        fwd = fe.forward_returns(w["close"], 3)
        f.iloc[0, :10] = np.nan                 # 注入缺失，验证成对完整
        fwd.iloc[1, 20:40] = np.nan
        ic = fe.ic_series(f, fwd, method=method)
        for t in ic.index[:-3]:
            a, b = f.loc[t], fwd.loc[t]
            mask = a.notna() & b.notna()
            r = sps.spearmanr(a[mask], b[mask]) if method == "rank" else sps.pearsonr(a[mask], b[mask])
            assert ic[t] == pytest.approx(r[0], abs=1e-9), f"{t} {method}"

    def test_min_obs_gives_nan(self):
        w = _world(n_dates=5, n_codes=100)
        f = w["log_mv"].copy()
        fwd = fe.forward_returns(w["close"], 1)
        f.iloc[0, 10:] = np.nan                   # 当日只剩 10 个观测
        ic = fe.ic_series(f, fwd, min_obs=30)
        assert np.isnan(ic.iloc[0])
        assert not np.isnan(ic.iloc[1])

    def test_summary_stats(self):
        ic = pd.Series([0.1, 0.2, 0.3, 0.4, 0.5])
        s = fe.ic_summary(ic)
        assert s["mean"] == pytest.approx(0.3)
        assert s["std"] == pytest.approx(0.158113883, rel=1e-6)
        assert s["icir"] == pytest.approx(0.3 / 0.158113883, rel=1e-6)
        assert s["n"] == 5
        assert s["t_stat"] == pytest.approx(0.3 / (0.158113883 / np.sqrt(5)), rel=1e-6)
        assert s["pos_ratio"] == pytest.approx(1.0)

    def test_empty_summary(self):
        s = fe.ic_summary(pd.Series(dtype=float))
        assert np.isnan(s["mean"]) and s["n"] == 0


class TestNeutralize:
    def test_residual_orthogonal_to_regressors(self):
        w = _world(n_dates=6, n_codes=400)
        ind_dm = pd.get_dummies(w["industry"]).astype(float)          # codes x industries
        resid = fe.neutralize(w["ret"], ind_dm, w["log_mv"])          # 收益对行业+市值回归
        assert np.allclose(resid.mean(axis=1), 0, atol=1e-8)
        corr = resid.corrwith(w["log_mv"], axis=1)
        assert (corr.abs() < 1e-8).all()                              # 与市值正交
        for date in resid.index:
            r = resid.loc[date]
            grp_mean = r.groupby(w["industry"]).mean()
            assert (grp_mean.abs() < 1e-8).all()                      # 各行业均值≈0

    def test_without_market_cap(self):
        w = _world(n_dates=4, n_codes=200)
        ind_dm = pd.get_dummies(w["industry"]).astype(float)
        resid = fe.neutralize(w["ret"], ind_dm, None)
        for date in resid.index:
            assert (resid.loc[date].groupby(w["industry"]).mean().abs() < 1e-8).all()

    def test_nan_input_stays_nan(self):
        w = _world(n_dates=3, n_codes=120)
        ind_dm = pd.get_dummies(w["industry"]).astype(float)
        f = w["ret"].copy()
        f.iloc[0, :5] = np.nan
        resid = fe.neutralize(f, ind_dm, w["log_mv"])
        assert resid.iloc[0, :5].isna().all()
        assert resid.iloc[0, 5:].notna().all()


class TestQuantileReturns:
    def test_monotonic_for_true_factor(self):
        """构造「因子值越高、未来收益越高」的数据，分组收益应逐组递增"""
        w = _world(n_dates=200)
        rng = w["rng"]
        signal = rng.normal(size=(200, 300))
        fwd2 = pd.DataFrame(signal * 0.01 + rng.normal(0, 0.02, (200, 300)),
                            index=w["close"].index, columns=w["close"].columns)
        factor = pd.DataFrame(signal, index=w["close"].index, columns=w["close"].columns)
        q = fe.quantile_returns(factor, fwd2, q=5)
        assert q["mean"].is_monotonic_increasing
        assert q["mean"].iloc[-1] - q["mean"].iloc[0] > 0

    def test_groups_cover_all(self):
        w = _world(n_dates=3, n_codes=100)
        fwd = fe.forward_returns(w["close"], 1)
        q = fe.quantile_returns(w["log_mv"], fwd, q=5)
        assert list(q.index) == ["Q1", "Q2", "Q3", "Q4", "Q5"]
        assert q["n"].min() >= 15                   # 100 只 / 5 组 = 20，只统计有数据的日期

    def test_all_constant_factor_returns_empty(self):
        w = _world(n_dates=3, n_codes=50)
        fwd = fe.forward_returns(w["close"], 1)
        f = pd.DataFrame(1.0, index=fwd.index, columns=fwd.columns)
        q = fe.quantile_returns(f, fwd, q=5)
        assert len(q) == 0


class TestSyntheticGates:
    """三个已知答案的合成因子——评估口自身的验收闸门"""

    def test_lookahead_factor_is_detected(self):
        w = _world(seed=1)
        fwd = fe.forward_returns(w["close"], 20)
        res = fe.evaluate(fwd, fwd)
        assert res["rank_ic_mean"] > 0.99
        assert res["q_top_minus_bottom"] > 0

    def test_noise_is_not_reported(self):
        w = _world(seed=2)
        fwd = fe.forward_returns(w["close"], 20)
        noise = pd.DataFrame(w["rng"].normal(size=fwd.shape), index=fwd.index, columns=fwd.columns)
        res = fe.evaluate(noise, fwd)
        assert abs(res["rank_ic_mean"]) < 0.03
        assert abs(res["ic_mean"]) < 0.03

    def test_industry_info_removed_by_neutralization(self):
        """行业信息因子（个股因子 = 所处行业的未来收益，不含任何个股特质信息）：
        中性化前 IC 显著非零，中性化后应≈0"""
        w = _world(seed=3, n_dates=250, industry_effect=0.02)
        fwd = fe.forward_returns(w["close"], 20)
        codes = list(fwd.columns)
        ind_ret = fwd.T.groupby(w["industry"].reindex(codes).values).transform("mean").T
        ind_ret.index = fwd.index
        before = fe.ic_summary(fe.ic_series(ind_ret, fwd, method="raw"))
        resid = fe.neutralize(ind_ret, pd.get_dummies(w["industry"]).astype(float), w["log_mv"])
        after = fe.ic_summary(fe.ic_series(resid, fwd, method="raw"))
        assert before["mean"] > 0.3, "行业信息因子的原始 IC 应显著非零"
        # 行业信息被完全剔除后残差无横截面方差 → 该日 IC 判为无效（NaN），不得给出任意数值
        assert after["n"] == 0 or abs(after["mean"]) < 0.02, f"中性化后 IC 应≈0，实际 {after['mean']:.4f}"

    def test_zero_variance_day_is_invalid_not_arbitrary(self):
        """横截面方差为 0 的日期，IC 必须是 NaN 而不是数值噪声"""
        w = _world(n_dates=4, n_codes=80)
        fwd = fe.forward_returns(w["close"], 1)
        f = w["log_mv"].copy()
        f.iloc[1] = f.iloc[1].mean()          # 该日全部相同
        ic = fe.ic_series(f, fwd, method="raw")
        assert np.isnan(ic.iloc[1])
        assert ic.dropna().index.tolist() != [] and np.isfinite(ic.dropna()).all()

    def test_constant_factor_is_not_grouped(self):
        """当日因子值全部相同时没有横截面信息，不应产生分组"""
        w = _world(n_dates=4, n_codes=50)
        fwd = fe.forward_returns(w["close"], 1)
        f = w["log_mv"].copy()
        f.iloc[0] = 1.0
        f.iloc[1] = 1.0
        q = fe.quantile_returns(f, fwd, q=5)
        assert len(q) == 5
        # 若常量日未被排除，全部 50 只会因并列落进 Q1，使 Q1 的样本数高于其他组
        assert q["n"].iloc[0] == pytest.approx(q["n"].iloc[-1])
        assert q["n"].max() == pytest.approx(10)       # 50 只 / 5 组

    def test_selftest_cli_passes(self, capsys):
        from research.factor_eval import selftest
        assert selftest(verbose=False) is True


class TestCorrelation:
    def test_matrix(self):
        w = _world(n_dates=50, n_codes=60)
        a = w["log_mv"]
        b = a + w["ret"] * 0.001
        c = w["ret"]
        m = fe.factor_correlation({"a": a, "b": b, "c": c})
        assert np.allclose(np.diag(m.values), 1.0)
        assert (m.values == m.values.T).all()
        assert m.loc["a", "b"] > 0.99
        assert abs(m.loc["a", "c"]) < 0.1
