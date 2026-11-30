"""需求 2：指定板块的封单率 / 开盘率，并与历史比对。

术语歧义处理（本模块把主流口径全部算出，不做单选）
----------------------------------------------------
* 封单率 seal_ratio_float    = Σ涨停股封单额 / Σ涨停股流通市值
* 封成比 seal_ratio_turnover = Σ涨停股封单额 / Σ涨停股成交额
* 封板率 seal_board_rate     = 涨停封住家数 / (涨停封住 + 炸板家数)
* 开盘率 gap_up_rate         = 板块内「今开 > 昨收」家数占比（最常用口径）
  gap_up_2pct / avg_gap      = 高开≥2% 占比 / 平均开盘涨幅

数据来源与已知局限
------------------
* 涨停池/炸板池：东财 push2ex，字段 fund=封单额(元)、ltsz=流通市值(元)、
  amount=成交额(元)、zbc=炸板次数。接口 date=YYYYMMDD 支持历史回补。
  注意返回体里的 qdate 是「查询日」而非数据日，不可用作数据时点。
* 板块成分股：东财 clist（b:BKxxxx），**是当前成分**，历史回看存在幸存者偏差。
* 开盘率历史：本地日线库 data/market/cn/stock/*.parquet 的 open/preclose，
  与实时快照口径可能不同（本地库可能滞后 1 个交易日，输出会标注截止日）。
* 港股无涨跌停制度，封单类指标不适用；本模块仅支持 A 股板块。
* 盘前 f17(今开)/f2/f3/f62 为 '-'，属正常；此时开盘率回退到本地日线库最近交易日。
"""
from __future__ import annotations

import statistics
from pathlib import Path

import pandas as pd

from config.settings import ROOT_DIR
from . import history, session, sources

METRIC_NAMES = {
    "seal_ratio_float": "封单率(封单额/流通市值,%)",
    "seal_ratio_turnover": "封成比(封单额/成交额,%)",
    "seal_board_rate": "封板率(封住/(封住+炸板),%)",
    "gap_up_rate": "开盘率/高开率(%)",
    "gap_up_2pct": "高开≥2%占比(%)",
    "avg_gap": "平均开盘涨幅(%)",
    "limit_up_count": "涨停家数",
    "broken_count": "炸板家数",
}
LOCAL_STOCK_DIR = Path(ROOT_DIR) / "data" / "market" / "cn" / "stock"


def resolve_board(query: str) -> dict:
    """按 BK 代码或名称解析板块，返回 {code,name,candidates}。"""
    q = (query or "").strip().upper()
    boards = []
    for kind in ("industry", "concept"):
        try:
            boards += sources.em_board_list(kind)
        except sources.SourceError:
            pass
    if q.startswith("BK"):
        for b in boards:
            if b["code"] == q:
                return {"code": q, "name": b["name"], "candidates": []}
        return {"code": q, "name": q, "candidates": []}
    # 优先精确匹配，其次按名称长度升序（"半导体" 应优先于 "半导体设备"）
    exact = [b for b in boards if (b["name"] or "") == q]
    hits = exact or sorted(
        [b for b in boards if q and q in (b["name"] or "")],
        key=lambda b: len(b["name"] or ""))
    if not hits:
        return {"code": "", "name": "", "candidates": []}
    return {"code": hits[0]["code"], "name": hits[0]["name"],
            "candidates": hits[:8]}


def ensure_pool(date: str, status: str) -> tuple[list[dict], bool]:
    """取涨停/炸板池；优先本地缓存。返回 (pool, from_cache)。

    空池不落库：盘前当日返回空是「尚无数据」，不是「历史上零涨停」。
    """
    cached = history.load_zt(date, status)
    if cached is not None:
        # DB 列名与接口字段名不同，统一映射回接口口径
        return [{
            "c": r["code"], "n": r["name"], "fund": r["fund"],
            "ltsz": r["ltsz"], "amount": r["amount"], "zbc": r["zbc"],
            "fbt": r["fbt"], "lbt": r["lbt"], "lbc": None,
            "hybk": r["industry"],
        } for r in cached], True
    try:
        pool = (sources.em_zt_pool(date) if status == "zt"
                else sources.em_zb_pool(date))
    except sources.SourceError:
        return [], False
    history.save_zt(date, status, pool)
    return pool, False


def _recent_trading_day() -> str:
    days = session.trading_days(limit=8)
    today = session.now_bj().strftime("%Y%m%d")
    past = [d for d in days if d < today]
    return past[-1] if past else today


def _live_gap(constituents: list[dict]) -> dict | None:
    """用 clist 快照算开盘率；盘前 f17 为 '-' 时返回 None。"""
    opens = []
    for x in constituents:
        o, p = sources._num(x.get("f17")), sources._num(x.get("f18"))
        if o is None or p is None or p <= 0 or o <= 0:
            continue
        opens.append((o / p - 1) * 100)
    if not opens:
        return None
    return {
        "gap_up_rate": 100.0 * sum(1 for g in opens if g > 0) / len(opens),
        "gap_up_2pct": 100.0 * sum(1 for g in opens if g >= 2) / len(opens),
        "avg_gap": statistics.fmean(opens),
        "n": len(opens),
    }


def local_gap_history(codes: list[str], dates: list[str],
                      sample_cap: int = 400) -> dict:
    """用本地日线库回算逐日开盘率。

    当日与历史**同源同算法**（都来自 open/preclose），避免把实时快照与
    本地历史两个不同口径直接比较（基准同质要求）。
    """
    out: dict[str, float] = {}
    out2: dict[str, float] = {}
    out_avg: dict[str, float] = {}
    counts: dict[str, int] = {}
    last_local = ""
    n_files = 0
    want = set(d.replace("-", "") for d in dates)
    files = [LOCAL_STOCK_DIR / f"{c}.parquet" for c in codes[:sample_cap]]
    acc: dict[str, list[float]] = {}
    for p in files:
        if not p.exists():
            continue
        try:
            df = pd.read_parquet(p, columns=["open", "preclose"], engine="pyarrow")
        except Exception:
            continue
        if df.empty:
            continue
        n_files += 1
        last_local = max(last_local, df.index.max().strftime("%Y%m%d"))
        for d, row in df.iterrows():
            key = d.strftime("%Y%m%d")
            if key not in want:
                continue
            o, pc = row.get("open"), row.get("preclose")
            if pd.isna(o) or pd.isna(pc) or pc <= 0 or o <= 0:
                continue
            acc.setdefault(key, []).append((float(o) / float(pc) - 1) * 100)
    for k, gaps in acc.items():
        out[k] = 100.0 * sum(1 for g in gaps if g > 0) / len(gaps)
        out2[k] = 100.0 * sum(1 for g in gaps if g >= 2) / len(gaps)
        out_avg[k] = statistics.fmean(gaps)
        counts[k] = len(gaps)
    return {"series": out, "series_gap2": out2, "series_avg": out_avg,
            "counts": counts, "n_files": n_files,
            "local_last_date": last_local}


def _metric_from_pools(zt: list[dict], zb: list[dict], codes: set[str]) -> dict:
    z = [x for x in zt if str(x.get("c", "")) in codes]
    b = [x for x in zb if str(x.get("c", "")) in codes]
    fund = sum(float(x.get("fund") or 0) for x in z)
    ltsz = sum(float(x.get("ltsz") or 0) for x in z)
    amount = sum(float(x.get("amount") or 0) for x in z)
    return {
        "seal_ratio_float": 100.0 * fund / ltsz if ltsz else None,
        "seal_ratio_turnover": 100.0 * fund / amount if amount else None,
        "seal_board_rate": 100.0 * len(z) / (len(z) + len(b)) if (z or b) else None,
        "limit_up_count": len(z),
        "broken_count": len(b),
        "seal_fund": fund,
        "_top": sorted(
            [{"code": str(x.get("c", "")), "name": x.get("n"),
              "fund": x.get("fund"), "fbt": x.get("fbt"),
              "lbc": x.get("lbc"), "zbc": x.get("zbc")} for x in z],
            key=lambda r: -(r["fund"] or 0))[:10],
    }


def _stats(series: list[float], value: float | None) -> dict:
    if not series:
        return {"n": 0}
    mean = statistics.fmean(series)
    med = statistics.median(series)
    sd = statistics.pstdev(series) if len(series) > 1 else 0.0
    return {
        "n": len(series), "mean": mean, "median": med,
        "min": min(series), "max": max(series), "std": sd,
        "pct_rank": (100.0 * sum(1 for x in series if x <= value) / len(series)
                     if value is not None else None),
        "vs_mean": (value / mean - 1 if mean else None) if value is not None else None,
        "zscore": ((value - mean) / sd if sd else None) if value is not None else None,
    }


def analyze(board: str, days: int = 20, asof: str | None = None) -> dict:
    """主入口。board 可为 BK 代码或板块名称；asof=YYYYMMDD/YYYY-MM-DD 回放。"""
    info = resolve_board(board)
    caveats = [
        "封单率/开盘率有多种口径，本模块全部输出，请按需取用（见指标名）",
        "板块成分股为当前成分，历史回看存在幸存者偏差",
        "涨停池 fund=封单额(元)；接口 qdate 是查询日不是数据日，已忽略",
        "港股无涨跌停，封单类指标仅适用 A 股板块",
        "东财资金/封单口径为行情商推算，非交易所披露数据",
        "开盘初期成交分母很小，封成比(封单额/成交额)可能异常放大，不宜跨期比较",
    ]
    if not info["code"]:
        return {"error": f"未找到板块「{board}」", "candidates": info["candidates"],
                "caveats": caveats}
    state = session.session_state("cn")
    target = (asof or "").replace("-", "")
    if not target:
        target = (state["now"][:10].replace("-", "")
                  if state["phase"] in ("trading", "lunch", "after_close")
                  else _recent_trading_day())
    replay = bool(asof) or state["phase"] in ("pre_open", "auction")

    try:
        cons = sources.em_constituents(info["code"])
    except sources.SourceError as e:
        return {"error": f"板块成分股获取失败: {e}", "board": info, "caveats": caveats}
    codes = {str(x.get("f12", "")) for x in cons}
    codes.discard("")

    # 盘中本地日线库通常还没有当日日线（收盘后才更新），且盘中封单快照
    # 与「全天收盘」历史不可比。故统一回退到最近已收盘交易日做同口径比对，
    # 盘中实时快照单列参考、不参与分位。
    live_snapshot_gap = None
    if state["phase"] in ("trading", "lunch", "auction"):
        probe = local_gap_history(sorted(codes), [target])
        if target not in probe["series"] and probe["local_last_date"] \
                and probe["local_last_date"] < target:
            caveats.append(
                f"盘中：本地日线库尚无 {target} 日线，已回退到最近收盘日 "
                f"{probe['local_last_date']} 做同口径比对；"
                "实时快照另列参考，不参与历史分位")
            target = probe["local_last_date"]
            live_snapshot_gap = _live_gap(cons)
            replay = True
    if state["phase"] == "trading" and target == state["now"][:10].replace("-", ""):
        caveats.append("⚠ 当日为盘中截至当前时刻的快照，历史为全天收盘值，"
                       "封成比/封板率不宜直接跨期比较")

    zt, zt_cached = ensure_pool(target, "zt")
    zb, zb_cached = ensure_pool(target, "zb")
    if not zt and not zb:
        caveats.append(f"{target} 涨停/炸板池为空：可能是盘前、休市或该日无涨停；"
                       "此时封单类指标不可用，不做「零涨停」结论")
    live_seal = _metric_from_pools(zt, zb, codes)
    hist_dates = [d for d in session.trading_days(limit=days + 10) if d < target][-days:]

    # 封单率历史：逐日回补涨停/炸板池（已缓存的不再请求）
    seal_keys = ("seal_ratio_float", "seal_ratio_turnover", "seal_board_rate",
                 "limit_up_count", "broken_count")
    seal_series: dict[str, list[float]] = {k: [] for k in seal_keys}
    seal_dates = []
    for d in hist_dates:
        z, _ = ensure_pool(d, "zt")
        b, _ = ensure_pool(d, "zb")
        if not z and not b:
            continue
        m = _metric_from_pools(z, b, codes)
        seal_dates.append(d)
        for k in seal_keys:
            if m[k] is not None:
                seal_series[k].append(m[k])

    # 开盘率：当日与历史统一用本地日线库 open/preclose，保证同源同算法。
    # 盘前 clist 的今开可能在上一交易日快照与今日竞价价之间切换，
    # 与涨停池的数据日期不一致，故仅在本地库缺该日时才降级并显著标注。
    local = local_gap_history(sorted(codes), hist_dates + [target])
    gap_from = f"本地日线库 {target}（open/preclose，与历史同源同算法）"
    live = dict(live_seal)
    if target in local["series"]:
        live["gap_up_rate"] = local["series"][target]
        live["gap_up_2pct"] = local["series_gap2"][target]
        live["avg_gap"] = local["series_avg"][target]
    else:
        live_gap = _live_gap(cons)
        if live_gap:
            live.update({k: live_gap[k] for k in
                         ("gap_up_rate", "gap_up_2pct", "avg_gap")})
            gap_from = "东财 clist 快照（本地库缺该日，与历史不同源）"
            caveats.append("⚠ 本地日线库缺该交易日，开盘率改用实时快照，"
                           "与历史序列不同源，可比性下降")
        else:
            caveats.append("开盘率不可得：本地库缺该日且实时快照今开为空")
    cov = local["counts"].get(target, 0)
    caveats.append(
        f"开盘率当日有效样本 {cov}/{local['n_files']} 只（本地库可读成分股文件数）；"
        f"本地库最新日期 {local['local_last_date'] or '未知'}，各标的截止日可能不一致；"
        "若滞后请先运行 `python main.py update`")

    hist_out = {}
    for k, vals in seal_series.items():
        hist_out[k] = _stats(vals, live.get(k))
    # 历史序列剔除 target，避免当日值自己污染分位
    for key, src in (("gap_up_rate", "series"),
                     ("gap_up_2pct", "series_gap2"),
                     ("avg_gap", "series_avg")):
        vals = [v for d, v in local[src].items() if d < target]
        hist_out[key] = _stats(vals, live.get(key))
    for k, h in hist_out.items():
        if isinstance(h, dict) and 0 < h.get("n", 0) < 5:
            caveats.append(f"⚠ {METRIC_NAMES.get(k, k)} 历史样本仅 {h['n']} 天，"
                           "分位与均值可靠性低，勿单独据此下结论")
    hist_out["_series_dates"] = seal_dates[-12:]
    hist_out["_gap_series"] = [
        {"date": f"{d[:4]}-{d[4:6]}-{d[6:]}", "value": v}
        for d, v in sorted(local["series"].items())[-12:]
    ]

    # 当日快照落库，累积历史（仅当有实际数据）
    if live.get("seal_board_rate") is not None or live.get("gap_up_rate") is not None:
        rows = [{"trade_date": target, "board": info["code"], "metric": k,
                 "value": live.get(k), "sample_size": len(codes),
                 "source": "em_pool/local_daily"}
                for k in METRIC_NAMES if live.get(k) is not None]
        try:
            history.save_sector_daily(rows)
        except Exception:
            pass

    meta = sources.stamp("em")
    return {
        "board": {"code": info["code"], "name": info["name"],
                  "constituents": len(codes), "candidates": info["candidates"]},
        "data_date": f"{target[:4]}-{target[4:6]}-{target[6:]}",
        "state": state,
        "is_replay": replay,
        "live": {k: live.get(k) for k in METRIC_NAMES},
        "metric_names": METRIC_NAMES,
        "history": hist_out,
        "top_limit_up": live_seal.get("_top", []),
        "live_snapshot_gap": live_snapshot_gap,
        "sources": {
            "封单/封板": meta["source"] + " 涨停池/炸板池",
            "开盘率(当日)": gap_from,
            "开盘率(历史)": "本地日线库 data/market/cn/stock（open/preclose）",
            "盘中快照参考": (f"东财 clist 今开/昨收 {state['now']}，不参与分位"
                             if live_snapshot_gap else "未取"),
            "zt_from_cache": zt_cached, "zb_from_cache": zb_cached,
        },
        "fetched_at": meta["fetched_at"],
        "caveats": caveats,
    }
