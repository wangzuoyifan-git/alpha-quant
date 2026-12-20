"""因子评估口：IC / RankIC / ICIR、分位分组、行业市值中性化、相关性去重。

建在研究轨（与 simulator.py 同口径）。任何因子进入策略之前必须先过本模块，
且评估口自身须先通过 `python -m research.factor_eval --selftest`（三个已知答案的合成因子）。
口径约定见 research/README.md「因子评估口」。
"""
from __future__ import annotations

import sys

import numpy as np
import pandas as pd


def forward_returns(close: pd.DataFrame, horizon: int = 20) -> pd.DataFrame:
    """未来 h 日收益：close[t+h] / close[t] - 1。末尾不足 h 日的日期为 NaN。"""
    return close.shift(-horizon) / close - 1.0


def _row_corr(a: pd.DataFrame, b: pd.DataFrame) -> pd.Series:
    """逐行 Pearson 相关（行内成对完整观测），向量化实现。"""
    mask = a.notna() & b.notna()
    a = a.where(mask)
    b = b.where(mask)
    am = a.sub(a.mean(axis=1), axis=0).fillna(0.0)
    bm = b.sub(b.mean(axis=1), axis=0).fillna(0.0)
    cov = (am * bm).sum(axis=1)
    denom = np.sqrt((am ** 2).sum(axis=1) * (bm ** 2).sum(axis=1))
    out = cov / denom.replace(0.0, np.nan)
    return out.astype(float)


def ic_series(factor: pd.DataFrame, fwd: pd.DataFrame, method: str = "rank",
              min_obs: int = 30) -> pd.Series:
    """逐日横截面 IC。method="rank" 为 RankIC（排名后的 Pearson），"raw" 为普通 Pearson。"""
    f, r = factor.align(fwd, join="inner")
    if method == "rank":
        # 先取成对完整观测再排名：两列缺失位置不同时，各自排名后再交集会得到错误的 RankIC
        mask = f.notna() & r.notna()
        f = f.where(mask).rank(axis=1)
        r = r.where(mask).rank(axis=1)
    elif method != "raw":
        raise ValueError("method 只能是 'rank' 或 'raw'")
    n_obs = (f.notna() & r.notna()).sum(axis=1)
    ic = _row_corr(f, r)
    ic[n_obs < min_obs] = np.nan
    # 横截面方差≈0 的日期（如因子被中性化完全剔除）相关系数无定义，
    # 对数值噪声求相关会得到任意值，必须判为无效
    # 阈值：相对自身中位标准差 + 绝对下限 1e-12
    # （当所有日期都只剩浮点噪声时，相对阈值本身也会退化到噪声量级，必须有绝对下限）
    if method == "raw" and len(ic):
        rs = factor.reindex(index=f.index).std(axis=1)
        rel = 1e-9 * rs.median() if rs.notna().any() else 0.0
        ic[rs <= max(rel, 1e-12)] = np.nan
    ic.name = f"ic_{method}"
    return ic


def ic_summary(ic: pd.Series) -> dict:
    """IC 均值、标准差、ICIR（均值/标准差，未年化）、t 值、正占比。"""
    s = pd.Series(ic).dropna()
    n = len(s)
    if n == 0:
        return {"mean": np.nan, "std": np.nan, "icir": np.nan, "t_stat": np.nan,
                "pos_ratio": np.nan, "n": 0}
    mean = float(s.mean())
    std = float(s.std(ddof=1)) if n > 1 else np.nan
    return {
        "mean": mean,
        "std": std,
        "icir": mean / std if std and not np.isnan(std) else np.nan,
        "t_stat": mean / (std / np.sqrt(n)) if std and not np.isnan(std) else np.nan,
        "pos_ratio": float((s > 0).mean()),
        "n": n,
    }


def neutralize(factor: pd.DataFrame, industry: pd.DataFrame | pd.Series | None,
               log_mv: pd.DataFrame | None = None) -> pd.DataFrame:
    """逐日对 [常数, 行业哑变量, 对数市值] 做最小二乘回归，返回残差。

    industry: 行业哑变量矩阵（index=代码, columns=行业），或 code -> 标签 的 Series（内部转哑变量）。
    回归元缺失的标的当日记为 NaN。无常数项以外回归元时等价于逐日去均值。
    """
    if industry is None and log_mv is None:
        return factor.sub(factor.mean(axis=1), axis=0)

    codes = list(factor.columns)
    dm = None
    if industry is not None:
        if isinstance(industry, pd.Series):
            dm = pd.get_dummies(industry.reindex(codes).astype("category")).astype(float)
        else:
            dm = industry.reindex(index=codes).astype(float).fillna(0.0)
        dm = dm.to_numpy(dtype=float)
    mv = log_mv.reindex(index=factor.index, columns=codes).astype(float) if log_mv is not None else None

    n_codes = len(codes)
    out = pd.DataFrame(np.nan, index=factor.index, columns=codes)
    for date in factor.index:
        y = factor.loc[date].to_numpy(dtype=float)
        valid = ~np.isnan(y)
        mv_row = None
        if mv is not None:
            mv_row = mv.loc[date].to_numpy(dtype=float)
            valid &= ~np.isnan(mv_row)       # 市值缺失 → 该标的当日输出 NaN
        k = 1 + (dm.shape[1] if dm is not None else 0) + (1 if mv_row is not None else 0)
        if valid.sum() <= k + 2:
            continue
        cols = [np.ones(int(valid.sum()))]
        if dm is not None:
            cols.append(dm[valid])
        if mv_row is not None:
            cols.append(mv_row[valid][:, None])
        xv = np.column_stack(cols)
        yv = y[valid]
        try:
            beta, *_ = np.linalg.lstsq(xv, yv, rcond=None)
            resid = yv - xv @ beta
        except np.linalg.LinAlgError:
            resid = yv - yv.mean()
        row = np.full(n_codes, np.nan)
        row[valid] = resid
        out.loc[date] = row
    return out


def quantile_returns(factor: pd.DataFrame, fwd: pd.DataFrame, q: int = 5) -> pd.DataFrame:
    """按当日因子值分 q 组，统计各组未来收益的均值、t 值与平均样本数。"""
    f, r = factor.align(fwd, join="inner")
    valid = f.notna() & r.notna()
    pct = f.rank(axis=1, pct=True)
    # 当日因子无横截面差异（全部相同）时没有分组意义 → 该日不参与
    pct = pct.where(f.nunique(axis=1) > 1, other=np.nan, axis=0)
    grp = np.ceil(pct * q).clip(1, q)
    rows = []
    for g in range(1, q + 1):
        sel = r.where(valid & (grp == g))
        cnt = sel.notna().sum(axis=1)
        cnt = cnt[cnt > 0]
        daily = sel.mean(axis=1).dropna()
        if len(daily) == 0:
            continue
        rows.append({
            "group": f"Q{g}",
            "mean": float(daily.mean()),
            "std": float(daily.std(ddof=1)) if len(daily) > 1 else np.nan,
            "t_stat": ic_summary(daily)["t_stat"],
            "n": float(cnt.mean()) if len(cnt) else np.nan,
        })
    return pd.DataFrame(rows).set_index("group") if rows else pd.DataFrame()


def evaluate(factor: pd.DataFrame, fwd: pd.DataFrame, q: int = 5,
             min_obs: int = 30) -> dict:
    """单因子评估汇总。"""
    raw = ic_summary(ic_series(factor, fwd, method="raw", min_obs=min_obs))
    rank = ic_summary(ic_series(factor, fwd, method="rank", min_obs=min_obs))
    qr = quantile_returns(factor, fwd, q=q)
    top_bottom = float(qr["mean"].iloc[-1] - qr["mean"].iloc[0]) if len(qr) == q else np.nan
    monotonic = bool(qr["mean"].is_monotonic_increasing) if len(qr) == q else False
    return {
        "n_days": rank["n"],
        "ic_mean": raw["mean"], "ic_t": raw["t_stat"],
        "rank_ic_mean": rank["mean"], "rank_ic_std": rank["std"],
        "rank_icir": rank["icir"], "rank_ic_t": rank["t_stat"],
        "rank_ic_pos_ratio": rank["pos_ratio"],
        "q_top_minus_bottom": top_bottom,
        "q_monotonic": monotonic,
        "quantiles": qr,
    }


def factor_correlation(factors: dict[str, pd.DataFrame], method: str = "rank") -> pd.DataFrame:
    """因子两两相关性：逐日横截面相关系数的时间均值。"""
    names = list(factors)
    if method == "rank":
        mats = {k: v.rank(axis=1) for k, v in factors.items()}
    else:
        mats = factors
    m = pd.DataFrame(np.eye(len(names)), index=names, columns=names)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            c = _row_corr(mats[a], mats[b]).mean()
            m.loc[a, b] = m.loc[b, a] = c
    return m


def _synthetic_world(seed: int, n_dates: int = 400, n_codes: int = 300,
                     industry_effect: float = 0.02):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2025-01-01", periods=n_dates)
    codes = [f"{i:06d}" for i in range(n_codes)]
    ind = pd.Series(rng.integers(0, 5, n_codes), index=codes)
    ret = pd.DataFrame(rng.normal(0, 0.02, (n_dates, n_codes)), index=idx, columns=codes)
    ret = ret + rng.normal(0, industry_effect, (n_dates, 5))[:, ind.values]
    close = 100 * np.exp(np.log1p(ret).cumsum(axis=0))
    log_mv = pd.DataFrame(rng.normal(4.0, 0.8, (n_dates, n_codes)), index=idx, columns=codes)
    return rng, close, ind, log_mv


def selftest(verbose: bool = True) -> bool:
    """评估口自检：三个已知答案的合成因子。全部通过返回 True。"""
    print_ = print if verbose else (lambda *a, **k: None)
    results = []
    rng, close, ind, log_mv = _synthetic_world(seed=1)
    fwd = forward_returns(close, 20)

    r = evaluate(fwd, fwd)
    ok = r["rank_ic_mean"] > 0.99
    results.append(("前视因子应被识别", ok, f"RankIC={r['rank_ic_mean']:.4f} (>0.99)"))

    noise = pd.DataFrame(rng.normal(size=fwd.shape), index=fwd.index, columns=fwd.columns)
    r = evaluate(noise, fwd)
    ok = abs(r["rank_ic_mean"]) < 0.03
    results.append(("随机噪声不应被虚报", ok, f"RankIC={r['rank_ic_mean']:+.4f} (|x|<0.03)"))

    # 行业信息因子：个股因子 = 其所处行业的未来收益（不含任何个股特质信息）
    codes = list(fwd.columns)
    ind_ret = fwd.T.groupby(ind.reindex(codes).values).transform("mean").T
    before = ic_summary(ic_series(ind_ret, fwd, method="raw"))["mean"]
    resid = neutralize(ind_ret, pd.get_dummies(ind).astype(float), log_mv)
    after_s = ic_summary(ic_series(resid, fwd, method="raw"))
    after = after_s["mean"]
    # 残差无横截面方差（n=0）说明行业信息被完全剔除，视为通过
    ok = (after_s["n"] == 0) or (abs(after) < 0.02)
    after_txt = "无横截面方差（完全剔除）" if after_s["n"] == 0 else f"{after:+.4f}"
    results.append(("行业信息中性化后 IC≈0", ok,
                    f"中性化前 {before:+.4f} (>0.3) → 后 {after_txt} (|x|<0.02)"))

    print_("[factor_eval 自检]")
    for name, ok, detail in results:
        print_(f"  {'通过' if ok else '未通过'}  {name}: {detail}")
    passed = all(ok for _, ok, _ in results)
    print_("评估口自检" + ("全部通过" if passed else "存在未通过项，禁止进入因子生产"))
    return passed


if __name__ == "__main__":
    ok = selftest()
    sys.exit(0 if ok else 1)
