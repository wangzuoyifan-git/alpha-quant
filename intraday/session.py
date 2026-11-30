"""交易时段与市场状态（统一北京时间 UTC+8，中国无夏令时，不用 tzdata 依赖）。"""
from datetime import datetime, timedelta, timezone, time as dtime

BJ = timezone(timedelta(hours=8))

# 连续竞价时段；pre 为集合竞价（成交量计入当日首根分钟线，口径见 open_volume）
SESSIONS = {
    "cn": {
        "name": "A股",
        "pre": (dtime(9, 15), dtime(9, 25)),
        "am": (dtime(9, 30), dtime(11, 30)),
        "pm": (dtime(13, 0), dtime(15, 0)),
        "open": dtime(9, 30),
        "close": dtime(15, 0),
    },
    "hk": {
        "name": "港股",
        "pre": (dtime(9, 0), dtime(9, 30)),
        "am": (dtime(9, 30), dtime(12, 0)),
        "pm": (dtime(13, 0), dtime(16, 0)),
        "open": dtime(9, 30),
        "close": dtime(16, 0),
    },
}


def now_bj() -> datetime:
    return datetime.now(BJ)


def _in(t: dtime, win) -> bool:
    return win[0] <= t <= win[1]


def session_state(market: str, at: datetime | None = None) -> dict:
    """返回 {phase, label, is_trading, minutes_since_open, cutoff}。

    cutoff 为「当日可比口径截止时刻」：盘中取当前时刻（上限 10:00），
    盘前/盘后取 10:00（完整开盘半小时）；用于历史窗口对齐。
    """
    cfg = SESSIONS[market]
    dt = at or now_bj()
    t = dt.timetz().replace(tzinfo=None)
    weekday = dt.weekday() < 5
    ten = dtime(10, 0)

    if not weekday:
        phase, label = "closed", "周末休市"
    elif t < cfg["pre"][0]:
        phase, label = "pre_open", "盘前（未开始竞价）"
    elif _in(t, cfg["pre"]):
        phase, label = "auction", "集合竞价"
    elif _in(t, cfg["am"]) or _in(t, cfg["pm"]):
        phase, label = "trading", "连续竞价"
    elif cfg["am"][1] < t < cfg["pm"][0]:
        phase, label = "lunch", "午间休市"
    elif t > cfg["close"]:
        phase, label = "after_close", "已收盘"
    else:
        phase, label = "pre_open", "盘前"

    if phase == "trading":
        cutoff = min(t, ten)
    elif phase in ("auction", "pre_open"):
        # 盘前没有当日成交，cutoff 仍取 10:00，但调用方须按「最近交易日回放」处理
        cutoff = ten
    else:
        cutoff = ten

    open_t = cfg["open"]
    minutes = 0
    if t > open_t:
        minutes = (t.hour * 60 + t.minute) - (open_t.hour * 60 + open_t.minute)
        # 扣除午休
        if t > cfg["am"][1]:
            minutes -= (cfg["pm"][0].hour * 60 + cfg["pm"][0].minute) - \
                       (cfg["am"][1].hour * 60 + cfg["am"][1].minute)
    return {
        "market": market,
        "market_name": cfg["name"],
        "phase": phase,
        "label": label,
        "is_trading": phase == "trading" and weekday,
        "minutes_since_open": max(0, minutes),
        "cutoff": cutoff.strftime("%H:%M"),
        "now": dt.strftime("%Y-%m-%d %H:%M:%S"),
        "weekday": weekday,
    }


def parse_tx_market_status(raw: str) -> dict:
    """解析腾讯分时接口 qt.market[0] 字符串，如
    '2026-11-30 09:08:10|HK_close_盘前交易|SH_close_未开盘|SZ_close_未开盘|...'
    返回官方侧状态文本；解析不出来返回 {}。"""
    out = {}
    if not raw:
        return out
    parts = raw.split("|")
    if parts:
        out["timestamp"] = parts[0]
    for p in parts[1:]:
        if "_" not in p:
            continue
        key, _, rest = p.partition("_")
        for tag in ("HK", "SH", "SZ", "NEWHK", "NEWSH", "NEWSZ"):
            if key == tag:
                out[tag] = rest
    return out


def trading_days(limit: int = 60, before: str | None = None) -> list[str]:
    """取最近 N 个交易日（YYYYMMDD），优先本地 meta 交易日历，兜底用工作日。"""
    days: list[str] = []
    try:
        import pandas as pd
        from pathlib import Path
        from config.settings import ROOT_DIR
        p = Path(ROOT_DIR) / "data" / "meta" / "calendar.parquet"
        if p.exists():
            df = pd.read_parquet(p, engine="pyarrow")
            col = None
            for c in ("is_trading", "is_trading_day", "is_open"):
                if c in df.columns:
                    col = c
                    break
            if col:
                s = df[df[col].astype(int) == 1]
                days = [d.strftime("%Y%m%d") for d in s.index]
            else:
                days = [d.strftime("%Y%m%d") for d in df.index]
    except Exception:
        days = []
    if not days:
        dt = now_bj()
        for _ in range(limit * 2):
            if dt.weekday() < 5:
                days.append(dt.strftime("%Y%m%d"))
            dt -= timedelta(days=1)
        days = sorted(days)
    # 本地日历常含未来交易日，默认裁到「今天之前」，避免把未来日期当历史
    if before is None:
        before = now_bj().strftime("%Y%m%d")
    days = [d for d in days if d < before.replace("-", "")]
    return sorted(set(days))[-limit:]
