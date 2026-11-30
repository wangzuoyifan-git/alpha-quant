"""需求 3：盘中实时 K 线 + 资金流（免鉴权公开接口，双通道降级）。

通道
----
* 实时快照：腾讯 qt.gtimg.cn（现价/今开/昨收/成交额/买卖一）
* 分钟 K 线：东财 push2his kline/get（规范 OHLC）→ 失败降级
  腾讯 ifzq.gtimg.cn mkline → 再失败用腾讯分时累计值差分构造近似 1 分钟 K 线
  （approx_ohlc=True，会在输出里显著标注，不可当精确 OHLC 用）
* 资金流：东财 fflow/kline/get（当日分时，累计值）+ fflow/daykline/get（日频历史）
  口径声明：东财「主力/超大单」按委托单金额分档推算，不是交易所披露的真实
  资金主体；港股该接口多数标的无数据。

以上均不需要 Level-2 或付费接口。真正需要付费的只有逐笔成交、十档委托、
真实席位/主力标识，本模块不涉及。
"""
from __future__ import annotations

from . import session, sources

PERIOD_KLT = {"m1": 1, "m5": 5, "m15": 15, "m30": 30, "m60": 60, "day": 101}


def _minute_to_bars(rows: list[dict], limit: int) -> list[dict]:
    """腾讯分时累计量 → 1 分钟近似 K 线（差分）。"""
    bars = []
    prev = None
    for r in rows:
        cv, ca = r.get("cum_volume"), r.get("cum_amount")
        if cv is None or ca is None:
            continue
        if prev is None:
            vol, amt = cv, ca
            op = r["price"]
        else:
            vol = cv - (prev.get("cum_volume") or 0)
            amt = ca - (prev.get("cum_amount") or 0)
            op = prev["price"]
        p = r["price"]
        prices = [x for x in (op, p) if x is not None]
        bars.append({
            "time": r["time"], "open": op, "close": p,
            "high": max(prices) if prices else None,
            "low": min(prices) if prices else None,
            "volume": max(0.0, vol), "amount": max(0.0, amt),
            "approx": True,
        })
        prev = r
    return bars[-limit:]


def fetch_kline(code: str, market: str, period: str, bars: int,
                as_index: bool = False) -> dict:
    # 指数代码与个股代码会重叠（如 000001 = 上证综指 / 平安银行），
    # 由调用方用 --index 显式指定，避免静默取错标的
    secid = (sources.em_index_secid(code) if as_index
             else sources.guess_secid(code, market))
    tx = sources.tx_code(code, market)
    notes = []
    approx = False

    try:
        rows = sources.em_kline(secid, klt=PERIOD_KLT[period], lmt=bars)
        if rows:
            return {"source": sources.SOURCE_LABEL["em"] + " kline/get",
                    "secid": secid, "period": period, "bars": rows[-bars:],
                    "approx": False, "notes": notes}
        notes.append("东财分钟K线返回空（可能盘前/非交易时段）")
    except sources.SourceError as e:
        notes.append(f"东财分钟K线不可用: {e}")
        # 港股 secid 有时是 116.xxxxx，指数是 100.HSI；再试一次直传
        try:
            rows = sources.em_kline(sources.guess_secid(code, market),
                                    klt=PERIOD_KLT[period], lmt=bars)
            if rows:
                return {"source": sources.SOURCE_LABEL["em"] + " kline/get(重试)",
                        "secid": code, "period": period, "bars": rows[-bars:],
                        "approx": False, "notes": notes}
        except sources.SourceError:
            pass

    try:
        rows = sources.tx_mkline(tx, period=period, n=min(bars * 2, 320))
        if rows:
            notes.append("已降级到腾讯 mkline 分钟K线")
            return {"source": sources.SOURCE_LABEL["tx"] + " mkline",
                    "secid": tx, "period": period, "bars": rows[-bars:],
                    "approx": False, "notes": notes}
    except sources.SourceError as e:
        notes.append(f"腾讯 mkline 不可用: {e}")

    try:
        m = sources.tx_minute(tx)
        rows = _minute_to_bars(m["rows"], bars)
        if rows:
            notes.append("已降级到腾讯分时累计值差分，仅为近似 OHLC，不可用于精确形态判断")
            approx = True
            return {"source": sources.SOURCE_LABEL["tx"] + " minute(差分)",
                    "secid": tx, "period": "m1", "bars": rows,
                    "approx": True, "notes": notes,
                    "minute_date": m["date"],
                    "market_status": m["market_status"]}
    except sources.SourceError as e:
        notes.append(f"腾讯分时不可用: {e}")
    return {"source": "", "secid": secid, "period": period, "bars": [],
            "approx": approx, "notes": notes}


def fetch_fund_flow(code: str, market: str, bars: int = 10,
                    daily: int = 5) -> dict:
    secid = sources.guess_secid(code, market)
    out = {"intraday": [], "daily": [], "notes": [], "secid": secid}
    try:
        rows = sources.em_fflow_minute(secid)
        out["intraday"] = rows[-bars:]
        if not rows:
            out["notes"].append("当日分时资金流为空（盘前/未开盘属正常）")
    except sources.SourceError as e:
        out["notes"].append(f"当日分时资金流不可用: {e}")
    try:
        out["daily"] = sources.em_fflow_daily(secid, lmt=daily)
        if not out["daily"]:
            out["notes"].append("日频资金流为空：港股/部分标的不覆盖")
    except sources.SourceError as e:
        out["notes"].append(f"日频资金流不可用: {e}")
    return out


def analyze(code: str, market: str = "cn", period: str = "m5",
            bars: int = 20, with_flow: bool = True,
            daily_flow: int = 5, as_index: bool = False) -> dict:
    if period not in PERIOD_KLT:
        return {"error": f"不支持的周期 {period}，可选 {list(PERIOD_KLT)}"}
    state = session.session_state(market)
    meta = sources.stamp("tx")
    caveats = [
        "东财资金流按委托单金额分档推算，非交易所披露的真实资金主体",
        "所有价格为行情商快照口径，非交易所逐笔；分钟K线时间戳为结束时刻",
        f"当前市场状态：{state['label']}（北京时间 {state['now']}）",
        "腾讯自选股 MCP 仅能在 WorkBuddy 会话内调用，CLI 直连同源公开 HTTP 接口",
    ]
    if state["phase"] in ("pre_open", "auction"):
        caveats.append("盘前时段：下列为最近交易日的收盘快照/分钟线，不是当日实时数据")

    if as_index:
        qcode = (("sz" if code.startswith("399") else "sh") + code
                 if market == "cn" else "hk" + code.upper())
    else:
        qcode = sources.tx_code(code, market)
    quote = {}
    try:
        q = sources.tx_quote([qcode])
        quote = next(iter(q.values()), {})
    except sources.SourceError as e:
        caveats.append(f"腾讯快照不可用: {e}")

    kl = fetch_kline(code, market, period, bars, as_index=as_index)
    caveats += kl.get("notes", [])
    if kl.get("approx"):
        caveats.append("⚠ 当前 K 线为分时差分近似 OHLC，请勿用于精确 K 线形态判断")
    if state["phase"] == "trading" and kl.get("bars"):
        caveats.append(f"最后一根 K 线 {kl['bars'][-1]['time']} 为当前进行中的"
                       "未完成 K 线，收盘前数值会持续变动")

    flow = fetch_fund_flow(code, market, bars=bars, daily=daily_flow) if with_flow else {}
    caveats += flow.get("notes", [])

    last = kl["bars"][-1] if kl["bars"] else None
    return {
        "code": code, "market": market,
        "name": quote.get("name", ""),
        "state": state,
        "quote": quote,
        "kline": {
            "period": kl.get("period"), "source": kl.get("source"),
            "approx": kl.get("approx", False),
            "last": last, "bars": kl.get("bars", []),
            "last_time": last["time"] if last else None,
            "minute_date": kl.get("minute_date"),
            "market_status": kl.get("market_status"),
        },
        "fund_flow": {
            "intraday": flow.get("intraday", []),
            "daily": flow.get("daily", []),
            "note": "intraday 为当日累计净额(元)，需相邻差分才是单分钟增量",
        },
        "sources": {
            "快照": sources.SOURCE_LABEL["tx"],
            "K线": kl.get("source") or "无可用通道",
            "资金流": sources.SOURCE_LABEL["em"] + " fflow" if with_flow else "未请求",
        },
        "fetched_at": meta["fetched_at"],
        "caveats": caveats,
    }
