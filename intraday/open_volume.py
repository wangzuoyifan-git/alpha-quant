"""需求 1：A股 / 港股开盘半小时成交量（额）与历史比对。

口径（务必与输出一同阅读）
--------------------------
* 5 分钟 K 线时间戳为「结束时刻」，09:35 代表 09:30~09:35，故开盘半小时 =
  09:35 / 09:40 / 09:45 / 09:50 / 09:55 / 10:00 六根之和；集合竞价量由数据源
  计入首根 K 线。
* A股 = 上证综指(1.000001) + 深证综指(0.399106) 成交额之和，覆盖沪深两市 A 股，
  **不含北交所、不含 ETF/债券**；港股 = 恒生指数(100.HSI) 成交额，
  **为恒指成分股口径，非港股全市场**。两个市场绝对值不可横向比较，
  只各自与自身历史序列比。
* 盘中会把「历史」截断到与当日相同的分钟数（向下取整到 5 分钟边界），
  避免 09:40 的 2 根去比完整 6 根造成假放量。
* 主指标用成交额（元），成交量（手）作辅助；跨期价格变化下金额更可比。
"""
from __future__ import annotations

import statistics
from datetime import datetime

from . import history, session, sources

BENCH = {
    "cn": [
        {"secid": "1.000001", "name": "上证综指", "scope": "沪市A股"},
        {"secid": "0.399106", "name": "深证综指", "scope": "深市A股"},
    ],
    "hk": [
        {"secid": "100.HSI", "name": "恒生指数", "scope": "恒指成分股"},
    ],
}
OPEN_BARS = ["09:35", "09:40", "09:45", "09:50", "09:55", "10:00"]
BAR_OFFSET = {b: i + 1 for i, b in enumerate(OPEN_BARS)}


def align_bar(hhmm: str) -> str:
    """把任意时刻向下对齐到已收盘的 5 分钟 K 线结束时刻。"""
    t = min(hhmm, "10:00")
    valid = [b for b in OPEN_BARS if b <= t]
    return valid[-1] if valid else ""


def _curve_from_kline(rows: list[dict], cutoff_bar: str) -> dict[str, dict]:
    """把 K 线按交易日聚合成「开盘至 cutoff_bar 的累计成交额/量」。"""
    by_day: dict[str, dict] = {}
    for r in rows:
        hm = r["time"][11:16]
        if hm not in BAR_OFFSET or hm > cutoff_bar:
            continue
        # 接口日期带横线、DB 存无横线，统一为 YYYYMMDD，避免同一天被当成两天
        d = by_day.setdefault(r["date"].replace("-", ""),
                              {"amount": 0.0, "volume": 0.0,
                               "bars": 0, "last_bar": ""})
        d["amount"] += r["amount"] or 0.0
        d["volume"] += r["volume"] or 0.0
        d["bars"] += 1
        d["last_bar"] = max(d["last_bar"], hm)
    # 只要完整窗口（或至少首根），避免半根 K 线污染
    return {d: v for d, v in by_day.items() if v["bars"] >= 1}


def _curve_from_db(market: str, cutoff_bar: str,
                   before: str | None = None) -> dict[str, dict]:
    """从 SQLite 累积快照还原同窗口曲线。"""
    if not cutoff_bar:
        return {}
    cutoff_off = BAR_OFFSET[cutoff_bar]
    rows = history.load_open_volume(market, before=before, limit=2000)
    by_day: dict[str, dict] = {}
    for r in rows:
        if r["minute_offset"] > cutoff_off:
            continue
        d = by_day.setdefault(r["trade_date"], {"amount": 0.0, "volume": 0.0,
                                                "bars": 0, "last_bar": "",
                                                "_off": 0})
        # DB 存的是累计值，同一天取不超过 cutoff 且最大 offset 的那条
        if r["minute_offset"] > d["_off"]:
            d["_off"] = r["minute_offset"]
            d["amount"] = r["cum_amount"] or 0.0
            d["volume"] = r["cum_volume"] or 0.0
            d["bars"] = r["minute_offset"]
            d["last_bar"] = OPEN_BARS[r["minute_offset"] - 1]
    for v in by_day.values():
        v.pop("_off", None)
    return by_day


def fetch_curve(market: str, cutoff_bar: str) -> dict[str, dict]:
    """从东财分钟 K 线拉取各基准指数的同窗口曲线并相加（A股沪+深）。"""
    merged: dict[str, dict] = {}
    for b in BENCH[market]:
        try:
            rows = sources.em_kline(b["secid"], klt=5, lmt=1500)
        except sources.SourceError:
            continue
        part = _curve_from_kline(rows, cutoff_bar)
        for d, v in part.items():
            agg = merged.setdefault(d, {"amount": 0.0, "volume": 0.0,
                                        "bars": 0, "last_bar": "", "missing": 0})
            agg["amount"] += v["amount"]
            agg["volume"] += v["volume"]
            agg["bars"] += v["bars"]
            agg["last_bar"] = max(agg["last_bar"], v["last_bar"])
    # A股必须两个指数都到齐，否则该日不可比
    need = len(BENCH[market])
    return {d: v for d, v in merged.items()
            if v["bars"] >= need * BAR_OFFSET.get(cutoff_bar, 1)}


def snapshot(market: str, cutoff_bar: str = "10:00") -> int:
    """把曲线落盘，长期累积突破接口 31 日上限。

    盘中 10:00 前接口会返回「进行中」的当日 K 线，此时不能把它当成
    完整半小时写进历史基线（否则永久污染）。当日仅在 cutoff_bar 对应
    时刻已过去后才写入；历史日期始终可写。
    """
    curve = fetch_curve(market, cutoff_bar)
    now = session.now_bj()
    today, now_hm = now.strftime("%Y%m%d"), now.strftime("%H:%M")
    rows = []
    for d, v in curve.items():
        if d == today and cutoff_bar > now_hm:
            continue
        rows.append({
            "trade_date": d.replace("-", ""), "market": market,
            "secid": "+".join(b["secid"] for b in BENCH[market]),
            "minute_offset": BAR_OFFSET.get(cutoff_bar, 6),
            "cum_amount": v["amount"], "cum_volume": v["volume"],
            "source": "em_kline_m5",
        })
    return history.save_open_volume(rows)


def _pct_rank(series: list[float], value: float) -> float:
    if not series:
        return float("nan")
    return 100.0 * sum(1 for x in series if x <= value) / len(series)


def _stats(series: list[float], value: float) -> dict:
    if not series:
        return {"n": 0}
    mean = statistics.fmean(series)
    med = statistics.median(series)
    sd = statistics.pstdev(series) if len(series) > 1 else 0.0
    return {
        "n": len(series),
        "mean": mean,
        "median": med,
        "min": min(series),
        "max": max(series),
        "std": sd,
        "pct_rank": _pct_rank(series, value),
        "vs_mean": value / mean - 1 if mean else None,
        "vs_median": value / med - 1 if med else None,
        "zscore": (value - mean) / sd if sd else None,
    }


def analyze(market: str = "cn", days: int = 20,
            asof: str | None = None, do_snapshot: bool = True) -> dict:
    """主入口。asof=YYYY-MM-DD 可指定回放日（该日视为「当日」，历史取其之前）。"""
    state = session.session_state(market)
    # 历史回放按完整半小时窗口，不受当前时刻限制
    cutoff_bar = "10:00" if asof else align_bar(state["cutoff"])
    if not cutoff_bar:
        return {
            "market": market,
            "market_name": session.SESSIONS[market]["name"],
            "state": state,
            "error": (f"当前 {state['cutoff']} 尚无已走完的 5 分钟 K 线"
                      "（首根 09:35 结束）。请 09:35 后再运行，或用 --date 回放历史。"),
            "caveats": [
                "不用未完成 K 线与完整历史窗口比较，避免系统性低估当日量能",
            ],
        }
    caveats = [
        f"窗口对齐至 {cutoff_bar}（当日与历史取相同根数），非完整半小时时不做放量结论",
        "5 分钟 K 线时间戳为结束时刻；集合竞价成交量由数据源计入首根",
    ]
    if market == "cn":
        caveats.append("A股 = 上证综指 + 深证综指成交额，含沪深 A 股，不含北交所/ETF/债券；"
                       "成交量单位为手，K线根数为两个基准之和")
    else:
        caveats.append("港股 = 恒生指数成交额（成分股口径，非港股全市场），不可与 A股 绝对值横比；"
                       "成交量单位为股（成分股合计），非手")

    if do_snapshot:
        try:
            snapshot(market, cutoff_bar)
        except Exception:
            pass

    live = fetch_curve(market, cutoff_bar)
    cached = _curve_from_db(market, cutoff_bar,
                            before=asof.replace("-", "") if asof else None)
    # 接口数据优先（口径一致），DB 补充接口已滑出窗口的更早日期
    curve = dict(cached)
    curve.update(live)

    dates = sorted(curve.keys())
    if asof:
        key = asof.replace("-", "")
        dates = [d for d in dates if d <= key]
        state = dict(state, label=f"历史回放 {asof}")
    if not dates:
        return {"market": market, "error": "无可用分钟数据（接口与本地库均为空）",
                "state": state, "caveats": caveats}

    today_key = dates[-1]
    today = curve[today_key]
    hist_dates = [d for d in dates if d < today_key][-days:]
    hist_amount = [curve[d]["amount"] for d in hist_dates]
    hist_volume = [curve[d]["volume"] for d in hist_dates]

    replay = state["phase"] in ("pre_open", "auction") or bool(asof)
    if replay:
        caveats.append("当前为盘前/回放：下列「当日」是最近交易日收盘后的完整窗口，不是实时盘中数据")

    meta = sources.stamp("em")
    return {
        "market": market,
        "market_name": session.SESSIONS[market]["name"],
        "state": state,
        "data_date": f"{today_key[:4]}-{today_key[4:6]}-{today_key[6:]}",
        "cutoff_bar": cutoff_bar,
        "is_replay": replay,
        "bench": BENCH[market],
        "volume_unit": "手" if market == "cn" else "股(指数成分合计)",
        "today": {
            "amount": today["amount"], "volume": today["volume"],
            "bars": today["bars"], "last_bar": today["last_bar"],
        },
        "history": {
            "days": days,
            "amount": _stats(hist_amount, today["amount"]),
            "volume": _stats(hist_volume, today["volume"]),
            "series": [
                {"date": f"{d[:4]}-{d[4:6]}-{d[6:]}",
                 "amount": curve[d]["amount"],
                 "volume": curve[d]["volume"],
                 "vs_mean": (curve[d]["amount"] /
                             statistics.fmean(hist_amount) - 1)
                 if hist_amount and statistics.fmean(hist_amount) else None}
                for d in dates[-min(12, len(dates)):]
            ],
        },
        "source": meta["source"],
        "fetched_at": meta["fetched_at"],
        "caveats": caveats,
    }


def analyze_both(days: int = 20, asof: str | None = None,
                 do_snapshot: bool = True) -> dict:
    return {m: analyze(m, days=days, asof=asof, do_snapshot=do_snapshot)
            for m in ("cn", "hk")}
