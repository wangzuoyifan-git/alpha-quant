"""
流动性与信用状态快照（docs/data.md 2.5「消费端」）

把 macro 域新增的 credit_spread / shibor / lpr 整理成一份状态快照，
挂到 agents.strategy_agent.evaluate_market_condition() 的 indicators["liquidity_credit"]。

设计约束（见 docs/data.md）：
  1. 不改既有 regime 标签——本模块只产出描述性信息，不参与 regime 判定；
  2. 只用历史分位，不设凭空的绝对阈值；历史不足 MIN_OBS 个观测时分位为 None；
  3. flags 只是状态描述，未经对未来收益的验证，不得直接用于调仓决策。
"""
from typing import Optional

import pandas as pd

MIN_OBS = 120            # 计算分位所需的最少历史观测数
WINDOW = 756             # 分位窗口：约 3 年交易日
HORIZON = 20             # 变化窗口：20 个交易日
HIGH_PCT, LOW_PCT = 0.90, 0.10
FAST_PCT = 0.95
RECENT_DAYS = 60         # LPR 变动「近期」的天数

# 测试时可替换；为 None 时使用 data.store_macro.load
load_macro = None


def _load(data_type: str):
    global load_macro
    if load_macro is not None:
        return load_macro(data_type)
    from data import store_macro
    return store_macro.load(data_type)


def _stat(s: pd.Series) -> Optional[dict]:
    """单条序列的：当前水平、20 日变化（bp）、水平分位、变化分位。"""
    s = pd.to_numeric(s, errors="coerce").dropna().sort_index()
    if s.empty:
        return None
    level = float(s.iloc[-1])
    out = {"date": s.index[-1].strftime("%Y-%m-%d"), "level": round(level, 4),
           "chg_20d_bp": None, "pct_3y": None, "chg_20d_pct": None}
    chg = None
    if len(s) > HORIZON:
        chg = level - float(s.iloc[-1 - HORIZON])
        out["chg_20d_bp"] = round(chg * 100, 2)                      # 单位 % → bp
    win = s.tail(WINDOW + 1)
    if len(win) >= MIN_OBS:
        out["pct_3y"] = round(float((win <= level).mean()), 4)
    d = s.diff(HORIZON).dropna().tail(WINDOW + 1)
    if chg is not None and len(d) >= MIN_OBS:
        out["chg_20d_pct"] = round(float((d <= chg).mean()), 4)
    return out


def _extreme_flags(stat: Optional[dict], prefix: str, rise: str, fall: str) -> list:
    """按分位两端极值给出标记；分位不可得时不给任何标记。"""
    flags = []
    if stat is None:
        return flags
    p, c, cp = stat.get("pct_3y"), stat.get("chg_20d_bp"), stat.get("chg_20d_pct")
    if p is not None:
        if p >= HIGH_PCT:
            flags.append(f"{prefix}_high")
        elif p <= LOW_PCT:
            flags.append(f"{prefix}_low")
    if c is not None and cp is not None:
        if cp >= FAST_PCT and c > 0:
            flags.append(rise)
        elif cp <= 1 - FAST_PCT and c < 0:
            flags.append(fall)
    return flags


def _lpr(df: pd.DataFrame, as_of: Optional[pd.Timestamp]) -> Optional[dict]:
    cols = [c for c in ("lpr_1y", "lpr_5y") if c in df.columns]
    df = df.dropna(subset=cols, how="all")
    if df.empty:
        return None
    df = df.sort_index()
    last = df.iloc[-1]
    out = {"date": df.index[-1].strftime("%Y-%m-%d"),
           "lpr_1y": round(float(last["lpr_1y"]), 2) if "lpr_1y" in last and pd.notna(last["lpr_1y"]) else None,
           "lpr_5y": round(float(last["lpr_5y"]), 2) if "lpr_5y" in last and pd.notna(last["lpr_5y"]) else None,
           "last_change_date": None, "direction": None, "days_since_change": None}
    prev = None
    for ts, row in df.iterrows():
        vals = tuple(float(row[c]) if c in row and pd.notna(row[c]) else None for c in cols)
        if prev is not None and vals != prev:
            out["last_change_date"] = ts.strftime("%Y-%m-%d")
            diffs = [v - p for v, p in zip(vals, prev) if v is not None and p is not None]
            if diffs:
                out["direction"] = ("cut" if all(d < 0 for d in diffs)
                                    else "hike" if all(d > 0 for d in diffs) else "mixed")
        prev = vals
    if out["last_change_date"] is not None:
        ref = as_of if as_of is not None else df.index[-1]
        out["days_since_change"] = int((ref - pd.Timestamp(out["last_change_date"])).days)
    return out


def liquidity_credit_snapshot(as_of: Optional[str] = None) -> Optional[dict]:
    """流动性与信用状态快照；三类数据都缺失时返回 None。

    as_of='YYYY-MM-DD'：只用该日及之前的数据（可做历史回看）。
    """
    cuts = {}
    for t in ("credit_spread", "shibor", "lpr"):
        try:
            df = _load(t)
        except Exception:
            df = None
        if df is not None and not df.empty:
            df = df.sort_index()
            if as_of is not None:
                df = df[df.index <= pd.Timestamp(as_of)]
            if not df.empty:
                cuts[t] = df
    if not cuts:
        return None

    cs, sh, lpr = cuts.get("credit_spread"), cuts.get("shibor"), cuts.get("lpr")
    out = {
        "as_of": max(df.index.max() for df in cuts.values()).strftime("%Y-%m-%d"),
        "credit_spread_3y": _stat(cs["spread_aaa_3y"]) if cs is not None and "spread_aaa_3y" in cs else None,
        "credit_spread_5y": _stat(cs["spread_aaa_5y"]) if cs is not None and "spread_aaa_5y" in cs else None,
        "shibor_3m": _stat(sh["3m"]) if sh is not None and "3m" in sh else None,
        "shibor_term_spread_3m_on": _stat(sh["3m"] - sh["on"]) if sh is not None and {"3m", "on"} <= set(sh.columns) else None,
        "lpr": _lpr(lpr, pd.Timestamp(as_of) if as_of is not None else None) if lpr is not None else None,
    }
    flags = []
    for key, prefix, rise, fall in (
            ("credit_spread_3y", "credit_spread", "credit_spread_widening_fast", "credit_spread_narrowing_fast"),
            ("credit_spread_5y", "credit_spread_5y", "credit_spread_5y_widening_fast", "credit_spread_5y_narrowing_fast"),
            ("shibor_3m", "shibor", "shibor_rising_fast", "shibor_falling_fast")):
        flags += _extreme_flags(out[key], prefix, rise, fall)
    l = out["lpr"]
    if l and l.get("days_since_change") is not None and l["days_since_change"] <= RECENT_DAYS:
        if l.get("direction") == "cut":
            flags.append("lpr_cut_recent")
        elif l.get("direction") == "hike":
            flags.append("lpr_hike_recent")
    out["flags"] = sorted(dict.fromkeys(flags))
    out["note"] = "状态描述，未经收益验证，不直接用于调仓"
    return out
