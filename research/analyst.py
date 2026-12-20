"""分析师预期衍生指标（研究轨，point-in-time）。契约见 docs/data.md 2.10。

口径：研报在发布当日即视为可见；同一机构对同一会计年度有多份研报时只取最近一份。
数据覆盖很窄（仅含有研报入库的股票），评估时必须同时报告覆盖率。
"""
from __future__ import annotations

import warnings

import numpy as np
import pandas as pd


def _prep(reports: pd.DataFrame, fy: str) -> pd.DataFrame:
    df = reports[reports["quarter"] == fy].copy()
    df["rd"] = pd.to_datetime(df["report_date"], format="%Y%m%d", errors="coerce")
    df = df.dropna(subset=["rd", "eps"])
    return df.sort_values(["code", "org_name", "rd"]).drop_duplicates(
        ["code", "org_name", "rd"], keep="last")


def consensus_eps(reports: pd.DataFrame, dates, fy: str) -> pd.DataFrame:
    """各日、各股票的一致预期 EPS（各机构最近一次预测的平均）。日期 × 代码宽表，不可得为 NaN。"""
    idx = pd.DatetimeIndex(dates)
    df = _prep(reports, fy)
    cols = sorted(reports["code"].unique())      # 含没有任何预测的股票 → 全 NaN 列，便于对齐
    out = pd.DataFrame(np.nan, index=idx, columns=cols, dtype=float)
    for code, g in df.groupby("code"):
        orgs = sorted(g["org_name"].unique())
        mat = np.full((len(idx), len(orgs)), np.nan)
        for j, org in enumerate(orgs):
            o = g[g["org_name"] == org]
            rd = o["rd"].values
            pos = np.searchsorted(rd, idx.values, side="right") - 1
            vals = np.where(pos >= 0, o["eps"].values[np.clip(pos, 0, None)], np.nan)
            mat[:, j] = vals
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)   # 全 NaN 行 → NaN
            out[code] = np.nanmean(mat, axis=1)
    return out


def coverage(reports: pd.DataFrame, dates, window_days: int = 180) -> pd.DataFrame:
    """各日、各股票在近 window_days 内发布过预测的机构数。"""
    idx = pd.DatetimeIndex(dates)
    df = _prep(reports, fy=_any_fy(reports))
    cols = sorted(reports["code"].unique())
    out = pd.DataFrame(0, index=idx, columns=cols, dtype=float)
    for code, g in df.groupby("code"):
        for org, o in g.groupby("org_name"):
            hit = np.zeros(len(idx), dtype=bool)
            for d in o["rd"].unique():                 # 同一机构多份研报只算一个机构
                hit |= (idx >= d) & (idx < d + pd.Timedelta(days=window_days))
            out[code] += hit.astype(float)
    return out


def _any_fy(reports: pd.DataFrame) -> str:
    q = reports["quarter"].astype(str)
    return q.mode().iloc[0] if len(q.mode()) else ""


def revision(cons: pd.DataFrame, days: int = 30) -> pd.DataFrame:
    """预期修正：consensus(t) / consensus(t − days 个自然日之前的最近可得值) − 1。"""
    idx = pd.DatetimeIndex(cons.index)
    target = idx - pd.Timedelta(days=days)
    union = idx.union(target)
    full = cons.reindex(union).sort_index().ffill()
    past = full.reindex(target).to_numpy(dtype=float)
    cur = cons.to_numpy(dtype=float)
    with np.errstate(divide="ignore", invalid="ignore"):
        out = cur / past - 1.0
    out[~np.isfinite(out)] = np.nan
    return pd.DataFrame(out, index=idx, columns=cons.columns)
