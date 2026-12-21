"""
data/downloader_events.py — 事件数据下载器

E1 定期事件日历：按规则自动生成全年事件日历
E2 企业事件：通过 Tushare 接口下载减持/质押/分红/回购/解禁/业绩预告数据
"""
import logging
import threading
import time
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Optional

import pandas as pd
import requests

from data.symbols import stock_ts_code

logger = logging.getLogger(__name__)

_FMT = "%Y%m%d"
_FMT_DASH = "%Y-%m-%d"

# 每接口限流（Tushare 约 200 次/分钟；留余量）
_EVENT_RATE_PER_MIN = 180
_EVENT_MIN_INTERVAL = 60.0 / _EVENT_RATE_PER_MIN
_rate_last: dict = {}
_rate_lock = threading.Lock()


def _throttle(key: str):
    """接口级最小间隔节流，保证单接口不超过 _EVENT_RATE_PER_MIN 次/分钟。"""
    with _rate_lock:
        now = time.monotonic()
        wait = _rate_last.get(key, 0.0) - now
        if wait > 0:
            time.sleep(wait)
            now = time.monotonic()
        _rate_last[key] = now + _EVENT_MIN_INTERVAL


def _api_call(fn, key: str, retries: int = 3, **kwargs):
    """带限流与指数退避重试的接口调用。"""
    for attempt in range(retries):
        _throttle(key)
        try:
            return fn(**kwargs)
        except Exception as e:
            if attempt == retries - 1:
                raise
            wait = 2.0 ** (attempt + 1)
            if "每分钟" in str(e) or "频率" in str(e):
                wait = 20.0
            logger.debug(f"{key} 第{attempt+1}次失败，{wait:.0f}s 后重试: {e}")
            time.sleep(wait)



def _log(msg: str):
    ts = datetime.now().strftime("%H:%M:%S")
    print(f"[{ts}] {msg}", flush=True)
    logger.info(msg)


# ═══════════════════════════════════════════════════════════════
# E1 — 定期事件日历
# ═══════════════════════════════════════════════════════════════

def build_calendar(year: int = None) -> list:
    """按规则生成全年事件日历"""
    year = year or datetime.now().year
    from data.store_events import save_event_calendar

    events = []
    events += _earnings_windows(year)
    events += _macro_release_dates(year)
    events += _fomc_dates(year)
    events += _cn_policy_dates(year)

    save_event_calendar(events)
    _log(f"E1 日历生成完毕: {len(events)} 条事件（{year}年）")
    return events


def _earnings_windows(year: int) -> list:
    """财报窗口期（中国上市公司披露规则）"""
    return [
        {
            "event_id": f"earnings_annual_{year}",
            "event_type": "earnings",
            "event_name": f"{year-1}年报窗口期",
            "date": f"{year}-01-01",
            "end_date": f"{year}-04-30",
            "impact_scope": "cn",
            "pre_window": 0,
            "post_window": 0,
            "confirmed": True,
        },
        {
            "event_id": f"earnings_q1_{year}",
            "event_type": "earnings",
            "event_name": f"{year}一季报窗口期",
            "date": f"{year}-04-01",
            "end_date": f"{year}-04-30",
            "impact_scope": "cn",
            "pre_window": 0,
            "post_window": 0,
            "confirmed": True,
        },
        {
            "event_id": f"earnings_semi_{year}",
            "event_type": "earnings",
            "event_name": f"{year}半年报窗口期",
            "date": f"{year}-07-01",
            "end_date": f"{year}-08-31",
            "impact_scope": "cn",
            "pre_window": 0,
            "post_window": 0,
            "confirmed": True,
        },
        {
            "event_id": f"earnings_q3_{year}",
            "event_type": "earnings",
            "event_name": f"{year}三季报窗口期",
            "date": f"{year}-10-01",
            "end_date": f"{year}-10-31",
            "impact_scope": "cn",
            "pre_window": 0,
            "post_window": 0,
            "confirmed": True,
        },
    ]


def _macro_release_dates(year: int) -> list:
    """宏观数据发布日（按经验近似日期，每月更新）"""
    events = []
    for m in range(1, 13):
        ym = f"{year}-{m:02d}"
        events += [
            {
                "event_id": f"macro_pmi_{year}{m:02d}",
                "event_type": "macro",
                "event_name": f"制造业PMI发布 ({ym})",
                "date": f"{_last_day(year, m)}",
                "end_date": f"{_last_day(year, m)}",
                "impact_scope": "cn",
                "pre_window": 1,
                "post_window": 1,
                "confirmed": False,
            },
            {
                "event_id": f"macro_cpi_ppi_{year}{m:02d}",
                "event_type": "macro",
                "event_name": f"CPI/PPI发布 ({ym})",
                "date": f"{year}-{m:02d}-09",
                "end_date": f"{year}-{m:02d}-09",
                "impact_scope": "cn",
                "pre_window": 3,
                "post_window": 1,
                "confirmed": False,
            },
            {
                "event_id": f"macro_m2_shrongji_{year}{m:02d}",
                "event_type": "macro",
                "event_name": f"M2/社融发布 ({ym})",
                "date": f"{year}-{m:02d}-12",
                "end_date": f"{year}-{m:02d}-12",
                "impact_scope": "cn",
                "pre_window": 2,
                "post_window": 1,
                "confirmed": False,
            },
        ]

    # GDP（季频，1/4/7/10月）
    for m in (1, 4, 7, 10):
        ym = f"{year}-{m:02d}"
        events.append({
            "event_id": f"macro_gdp_{year}q{(m+2)//3}",
            "event_type": "macro",
            "event_name": f"GDP发布 ({ym})",
            "date": f"{year}-{m:02d}-18",
            "end_date": f"{year}-{m:02d}-18",
            "impact_scope": "cn",
            "pre_window": 3,
            "post_window": 1,
            "confirmed": False,
        })

    return events


def _fomc_dates(year: int) -> list:
    """美联储议息日（2026年为已知日程，其余年份用近似规则）"""
    fomc_schedule = {
        2026: [
            ("2026-01-28", "2026-01-29"),
            ("2026-03-18", "2026-03-19"),
            ("2026-05-06", "2026-05-07"),
            ("2026-06-17", "2026-06-18"),
            ("2026-07-29", "2026-07-30"),
            ("2026-09-16", "2026-09-17"),
            ("2026-11-04", "2026-11-05"),
            ("2026-12-16", "2026-12-17"),
        ],
        2027: [
            ("2027-01-27", "2027-01-28"),
            ("2027-03-17", "2027-03-18"),
            ("2027-05-05", "2027-05-06"),
            ("2027-06-16", "2027-06-17"),
            ("2027-07-28", "2027-07-29"),
            ("2027-09-15", "2027-09-16"),
            ("2027-11-03", "2027-11-04"),
            ("2027-12-15", "2027-12-16"),
        ],
    }
    schedule = fomc_schedule.get(year, [])
    if not schedule:
        # 近似规则：大约每6-7周一次
        d = datetime(year, 1, 28)
        while d.year == year:
            end = d + timedelta(days=1)
            schedule.append((d.strftime(_FMT_DASH), end.strftime(_FMT_DASH)))
            d += timedelta(days=49)
    return [
        {
            "event_id": f"fomc_{start.replace('-', '')}",
            "event_type": "macro",
            "event_name": f"FOMC议息会议 ({start}~{end})",
            "date": start,
            "end_date": end,
            "impact_scope": "global",
            "pre_window": 5,
            "post_window": 3,
            "confirmed": year >= 2025,
        }
        for start, end in schedule
    ]


def _cn_policy_dates(year: int) -> list:
    """中国政策会议日历"""
    events = [
        {
            "event_id": f"two_sessions_{year}",
            "event_type": "policy",
            "event_name": f"全国两会 ({year}年)",
            "date": f"{year}-03-04",
            "end_date": f"{year}-03-11",
            "impact_scope": "cn",
            "pre_window": 5,
            "post_window": 3,
            "confirmed": True,
        },
        {
            "event_id": f"politburo_apr_{year}",
            "event_type": "policy",
            "event_name": f"政治局会议 (4月)",
            "date": f"{year}-04-25",
            "end_date": f"{year}-04-25",
            "impact_scope": "cn",
            "pre_window": 2,
            "post_window": 2,
            "confirmed": False,
        },
        {
            "event_id": f"politburo_jul_{year}",
            "event_type": "policy",
            "event_name": f"政治局会议 (7月)",
            "date": f"{year}-07-25",
            "end_date": f"{year}-07-25",
            "impact_scope": "cn",
            "pre_window": 2,
            "post_window": 2,
            "confirmed": False,
        },
        {
            "event_id": f"politburo_oct_{year}",
            "event_type": "policy",
            "event_name": f"政治局会议 (10月)",
            "date": f"{year}-10-25",
            "end_date": f"{year}-10-25",
            "impact_scope": "cn",
            "pre_window": 2,
            "post_window": 2,
            "confirmed": False,
        },
        {
            "event_id": f"cec_{year}",
            "event_type": "policy",
            "event_name": f"中央经济工作会议 ({year}年)",
            "date": f"{year}-12-15",
            "end_date": f"{year}-12-15",
            "impact_scope": "cn",
            "pre_window": 5,
            "post_window": 3,
            "confirmed": False,
        },
    ]
    return events


def _last_day(year: int, month: int) -> str:
    """返回该月的最后一天字符串"""
    if month == 12:
        return f"{year}-12-31"
    next_m = datetime(year, month + 1, 1)
    last = next_m - timedelta(days=1)
    return last.strftime(_FMT_DASH)


# ═══════════════════════════════════════════════════════════════
# E2 — 企业事件下载（Tushare）
# ═══════════════════════════════════════════════════════════════

def _digits(d: str) -> str:
    return d.replace("-", "")


def _parse(d: str) -> datetime:
    return datetime.strptime(d, _FMT_DASH)


def _week_segments(start: str, end: str):
    """把 [start,end] 切成每段 ≤7 天（回购接口单次上限 2000 行）。"""
    cur, last = _parse(start), _parse(end)
    while cur <= last:
        seg = min(cur + timedelta(days=6), last)
        yield cur.strftime(_FMT_DASH), seg.strftime(_FMT_DASH)
        cur = seg + timedelta(days=1)


def _month_segments(start: str, end: str):
    """把 [start,end] 切成自然月。"""
    cur, last = _parse(start), _parse(end)
    while cur <= last:
        if cur.month == 12:
            month_end = datetime(cur.year, 12, 31)
        else:
            month_end = datetime(cur.year, cur.month + 1, 1) - timedelta(days=1)
        seg = min(month_end, last)
        yield cur.strftime(_FMT_DASH), seg.strftime(_FMT_DASH)
        cur = seg + timedelta(days=1)


def _iter_days(start: str, end: str):
    cur, last = _parse(start), _parse(end)
    while cur <= last:
        yield cur.strftime(_FMT_DASH)
        cur += timedelta(days=1)


def _trade_days(pro, start: str, end: str) -> list:
    df = _api_call(pro.trade_cal, "trade_cal", exchange="SSE",
                   start_date=_digits(start), end_date=_digits(end),
                   is_open="1", fields="cal_date")
    if df is None or df.empty:
        return []
    return sorted(df["cal_date"].tolist())


# ---- 行 -> 事件 构造（单只/多只通用，ts_code 取自数据行） ----

def _reduce_events_from_df(df) -> list:
    events = []
    if df is None or df.empty:
        return events
    for _, row in df.iterrows():
        ts_code = str(row.get("ts_code") or "")
        ann_date = _fmt_date(row.get("ann_date"))
        if not ts_code or not ann_date:
            continue
        holder = str(row.get("holder_name", "unknown"))[:20]
        in_de = row.get("in_de", "")
        events.append({
            "event_id": f"reduce_{ts_code}_{ann_date.replace('-', '')}_{holder}",
            "code": ts_code.split(".")[0],
            "event_type": "increase" if in_de == "I" else "reduce",
            "date": ann_date,
            "end_date": None,
            "detail": {
                "holder_name": row.get("holder_name", ""),
                "holder_type": row.get("holder_type", ""),
                "change_vol": _fmt_float(row.get("change_vol")),
                "change_ratio": _fmt_float(row.get("change_ratio")),
                "after_ratio": _fmt_float(row.get("after_ratio")),
                "avg_price": _fmt_float(row.get("avg_price")),
            },
            "source": "tushare",
            "phase": 1,
        })
    return events


def _repurchase_events_from_df(df, start: str, end: str) -> list:
    events = []
    if df is None or df.empty:
        return events
    for _, row in df.iterrows():
        ts_code = str(row.get("ts_code") or "")
        ann = _fmt_date(row.get("ann_date"))
        if not ts_code or not ann or ann < start or ann > end:
            continue
        proc = str(row.get("proc", "") or "")
        events.append({
            "event_id": f"buyback_{ts_code}_{ann.replace('-', '')}_{proc}",
            "code": ts_code.split(".")[0],
            "event_type": "buyback",
            "date": ann,
            "end_date": _fmt_date(row.get("end_date")),
            "detail": {
                "proc": proc,
                "vol": _fmt_float(row.get("vol")),
                "amount": _fmt_float(row.get("amount")),
                "high_limit": _fmt_float(row.get("high_limit")),
                "low_limit": _fmt_float(row.get("low_limit")),
            },
            "source": "tushare",
            "phase": 1,
        })
    return events


def _pledge_events_from_df(df) -> list:
    events = []
    if df is None or df.empty:
        return events
    for _, row in df.iterrows():
        ts_code = str(row.get("ts_code") or "")
        end_d = _fmt_date(row.get("end_date"))
        if not ts_code or not end_d:
            continue
        events.append({
            "event_id": f"pledge_{ts_code}_{end_d.replace('-', '')}",
            "code": ts_code.split(".")[0],
            "event_type": "pledge",
            "date": end_d,
            "end_date": None,
            "detail": {
                "pledge_count": int(row["pledge_count"]) if pd.notna(row.get("pledge_count")) else None,
                "unrest_pledge": _fmt_float(row.get("unrest_pledge")),
                "rest_pledge": _fmt_float(row.get("rest_pledge")),
                "total_share": _fmt_float(row.get("total_share")),
                "pledge_ratio": _fmt_float(row.get("pledge_ratio")),
            },
            "source": "tushare",
            "phase": 1,
        })
    return events


def _dividend_events_from_df(df) -> list:
    events = []
    if df is None or df.empty:
        return events
    for _, row in df.iterrows():
        ts_code = str(row.get("ts_code") or "")
        ann_date = _fmt_date(row.get("ann_date"))
        if not ts_code or not ann_date:
            continue
        ex_date = _fmt_date(row.get("ex_date"))
        events.append({
            "event_id": f"dividend_{ts_code}_{ann_date.replace('-', '')}",
            "code": ts_code.split(".")[0],
            "event_type": "dividend",
            "date": ann_date,
            "end_date": ex_date,
            "detail": {
                "cash_div": _fmt_float(row.get("cash_div")),
                "cash_div_tax": _fmt_float(row.get("cash_div_tax")),
                "stk_div": _fmt_float(row.get("stk_div")),
                "stk_bo_rate": _fmt_float(row.get("stk_bo_rate")),
                "record_date": _fmt_date(row.get("record_date")),
                "ex_date": ex_date,
                "pay_date": _fmt_date(row.get("pay_date")),
                "div_proc": row.get("div_proc", ""),
            },
            "source": "tushare",
            "phase": 1,
        })
    return events


def _unlock_events_from_em(df) -> list:
    """限售股解禁：东方财富解禁表一行对应「一只股票的一个解禁日」，直接转成一条事件。

    股数单位是万股。两个比例字段接口返回的是小数（0.3604 表示 36.04%），乘以 100 后以 % 保存，
    与 Tushare share_float 的 float_ratio 口径一致（见 docs/data.md 2.7 节）。
    """
    events = []
    if df is None or df.empty:
        return events
    for _, row in df.iterrows():
        code = str(row.get("SECURITY_CODE") or "").split(".")[0]
        day = _fmt_date(str(row.get("FREE_DATE") or "")[:10])
        if not code or not day:
            continue
        actual = _fmt_float(row.get("CURRENT_FREE_SHARES")) or 0.0
        planned = _fmt_float(row.get("ABLE_FREE_SHARES")) or 0.0
        raw_holders = row.get("BATCH_HOLDER_NUM")
        ratio = _fmt_float(row.get("TOTAL_RATIO"))
        ratio_of_float = _fmt_float(row.get("FREE_RATIO"))
        events.append({
            "event_id": f"unlock_{stock_ts_code(code)}_{day.replace('-', '')}",
            "code": code,
            "event_type": "unlock",
            "date": day,
            "end_date": None,
            "detail": {
                # 实际解禁数量为 0（延期或未解禁）时取计划数量
                "float_share": (actual or planned) * 10000,
                "planned_share": planned * 10000,
                "float_ratio": None if ratio is None else ratio * 100,
                "float_ratio_of_float": None if ratio_of_float is None else ratio_of_float * 100,
                "share_types": [t.strip() for t in str(row.get("FREE_SHARES_TYPE") or "").split(",") if t.strip()],
                "holder_count": int(raw_holders) if raw_holders is not None and pd.notna(raw_holders) else None,
                "holders_complete": False,     # 由 Tushare 股东明细补充后更新
                "top_holders": [],
                "ann_date": None,
            },
            "source": "eastmoney",
            "phase": 1,
        })
    return events


def _unlock_holders_from_df(df) -> dict:
    """把 Tushare share_float 的股东行整理成 {ts_code: {top_holders, ann_date}}，只用于补充股东明细。

    同一股东会随不同公告各出现一次，股数可能不同（期间发生转增），取最新公告的股数；
    公告日取最早的。complete 表示当日返回是否完整（未达到 10000 行上限）。
    """
    n = 0 if df is None else len(df)
    out: dict = {"complete": n < UNLOCK_ROW_CAP}
    if not n:
        return out
    df = df.dropna(subset=["ts_code", "holder_name"]).sort_values("ann_date")
    latest = df.drop_duplicates(subset=["ts_code", "float_date", "holder_name", "share_type"], keep="last")
    for ts_code, g in latest.groupby("ts_code"):
        anns = [d for d in df.loc[df["ts_code"] == ts_code, "ann_date"].map(_fmt_date) if d]
        g = g.assign(share=pd.to_numeric(g["float_share"], errors="coerce").fillna(0.0))
        g = g.sort_values("share", ascending=False)
        out[str(ts_code)] = {"top_holders": g["holder_name"].astype(str).tolist()[:5],
                             "ann_date": min(anns) if anns else None}
    return out


_FORECAST_TEXT_LIMIT = 300      # change_reason 原因说明较长，超出部分截断


def _forecast_events_from_df(df) -> list:
    """业绩预告 (Tushare forecast)。净利润字段的单位是万元，原样保存。"""
    events = {}
    if df is None or df.empty:
        return []
    for _, row in df.iterrows():
        ts_code = str(row.get("ts_code") or "")
        ann_date = _fmt_date(row.get("ann_date"))
        period = _fmt_date(row.get("end_date"))
        if not ts_code or not ann_date or not period:
            continue
        change_reason = str(row.get("change_reason") or "") if pd.notna(row.get("change_reason")) else ""
        # 同一股票、同一公告日、同一报告期可能有多行（修正），保留最后一行
        eid = f"forecast_{ts_code}_{ann_date.replace('-', '')}_{period.replace('-', '')}"
        events[eid] = {
            "event_id": eid,
            "code": ts_code.split(".")[0],
            "event_type": "forecast",
            "date": ann_date,
            "end_date": None,
            "detail": {
                "report_period": period,
                "type": str(row.get("type") or "") if pd.notna(row.get("type")) else "",
                "p_change_min": _fmt_float(row.get("p_change_min")),
                "p_change_max": _fmt_float(row.get("p_change_max")),
                "net_profit_min": _fmt_float(row.get("net_profit_min")),
                "net_profit_max": _fmt_float(row.get("net_profit_max")),
                "last_parent_net": _fmt_float(row.get("last_parent_net")),
                "first_ann_date": _fmt_date(row.get("first_ann_date")),
                "update_flag": str(row.get("update_flag") or "") if pd.notna(row.get("update_flag")) else "",
                "summary": str(row.get("summary") or "") if pd.notna(row.get("summary")) else "",
                "change_reason": change_reason[:_FORECAST_TEXT_LIMIT],
            },
            "source": "tushare",
            "phase": 1,
        }
    return list(events.values())


def _limit_per_code(events: list, max_records: int) -> list:
    """每只股票只保留最新 max_records 条（与逐只路径口径一致）。"""
    if max_records <= 0:
        return events
    by = defaultdict(list)
    for e in events:
        by[e["code"]].append(e)
    out = []
    for es in by.values():
        es.sort(key=lambda e: e["date"], reverse=True)
        out.extend(es[:max_records])
    return out


def _merge_events(by_code: dict, events: list) -> None:
    for e in events:
        by_code[e["code"]].append(e)


UNLOCK_ROW_CAP = 10000      # Tushare share_float 单次查询的行数上限，达到即为被截断
_EM_LIFT_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
_EM_LIFT_COLS = ("SECURITY_CODE,SECURITY_NAME_ABBR,FREE_DATE,CURRENT_FREE_SHARES,ABLE_FREE_SHARES,"
                 "FREE_RATIO,TOTAL_RATIO,FREE_SHARES_TYPE,BATCH_HOLDER_NUM")
_EM_LIFT_NO_DATA = ("9201", "返回数据为空")   # 当天没有解禁时接口返回的 code 和 message


def _em_lift_stage(flt: str) -> pd.DataFrame:
    """查询东方财富「限售解禁」批次表，flt 是过滤表达式，如 (FREE_DATE='2026-12-25')。

    每页 500 行，按页数取全。当天没有解禁时接口返回 success=false 且 message 为「返回数据为空」，
    这种情况返回空表；其余 success=false 抛错，不能把接口失败当成「没有数据」。
    """
    rows, page, pages = [], 1, 1
    while page <= pages:
        params = {"sortColumns": "SECURITY_CODE", "sortTypes": "1", "pageSize": "500", "pageNumber": str(page),
                  "reportName": "RPT_LIFT_STAGE", "filter": flt, "columns": _EM_LIFT_COLS,
                  "source": "WEB", "client": "WEB"}
        js = requests.get(_EM_LIFT_URL, params=params, timeout=20).json()
        if not js.get("success"):
            if str(js.get("code")) == _EM_LIFT_NO_DATA[0] and js.get("message") == _EM_LIFT_NO_DATA[1]:
                break
            raise RuntimeError(f"东方财富解禁表查询失败: {js.get('message')}")
        res = js.get("result") or {}
        rows += res.get("data") or []
        pages = int(res.get("pages") or 0)
        page += 1
    return pd.DataFrame(rows)


def _collect_unlock_batch(pro, start: str, end: str, today: Optional[str]) -> tuple:
    """限售股解禁：对 [start, end] 和今天起未来 30 天内的每个解禁日各查一次。返回 (事件, 失败次数)。

    清单和合计数取自东方财富解禁表（每只股票每个解禁日一行）。Tushare share_float 按股东逐行返回，
    单次 10000 行会被截断，只用来补充前几大股东；它失败时事件照常保留。
    """
    by_id: dict = {}
    fails = 0
    last = end
    if today:
        horizon = (_parse(today) + timedelta(days=29)).strftime(_FMT_DASH)     # 含今天共 30 天
        last = max(last, horizon)
    for day in _iter_days(start, last):
        try:
            events = _unlock_events_from_em(_em_lift_stage(f"(FREE_DATE='{day}')"))
        except Exception as ex:
            logger.warning(f"解禁 解禁日 {day} 查询东方财富解禁表失败: {ex}")
            fails += 1
            continue
        holders: dict = {}
        if events and pro is not None:
            try:
                df = _api_call(pro.share_float, "share_float", float_date=_digits(day))
                holders = _unlock_holders_from_df(df)
                if not holders["complete"]:
                    logger.warning(f"解禁日 {day} 的 Tushare 股东明细达到 {UNLOCK_ROW_CAP} 行上限，"
                                    "前几大股东不完整（清单和合计数不受影响）")
            except Exception as ex:
                logger.warning(f"解禁 解禁日 {day} 补充股东明细失败: {ex}")
                fails += 1
        for ev in events:
            h = holders.get(ev["event_id"][len("unlock_"):].rsplit("_", 1)[0])
            if h:
                ev["detail"].update(top_holders=h["top_holders"], ann_date=h["ann_date"])
            ev["detail"]["holders_complete"] = bool(h) and holders.get("complete", False)
            by_id[ev["event_id"]] = ev
    return list(by_id.values()), fails


def _collect_forecast_batch(pro, start: str, end: str) -> tuple:
    """业绩预告：按公告日逐日抓取（自然日），从断点的下一天开始。返回 (事件, 失败次数)。

    接口只接受单个公告日，周六也有公告，所以不能按交易日抓。断点必须连续：
    某一天失败就停止，断点停在最后一个成功的日子，下次从这里继续。
    """
    from data.store_events import save_sync_meta, sync_meta
    done = sync_meta().get("forecast_done")
    cur = start
    if done:
        nxt = (_parse(done) + timedelta(days=1)).strftime(_FMT_DASH)
        cur = max(start, nxt)
    events, last_ok, fails = [], None, 0
    for day in _iter_days(cur, end):
        try:
            df = _api_call(pro.forecast, "forecast", ann_date=_digits(day))
            events += _forecast_events_from_df(df)
            last_ok = day
        except Exception as ex:
            logger.warning(f"业绩预告 {day} 失败，断点停在 {last_ok or '起点之前'}: {ex}")
            fails += 1
            break
    if last_ok:
        save_sync_meta({"forecast_done": last_ok})
    return events, fails


def _collect_corp_events_batch(pro, start: str, end: str,
                               pledge_limit: int, dividend_limit: int,
                               repurchase_limit: int,
                               today: Optional[str] = None):
    """按日期批量拉取全市场企业事件，返回 ({code: [events]}, 统计)。

    替代逐只 4 接口 × ~5500 只的调用（~2.2 万次），改为：
      减持 按月 / 回购 按周(单次上限 2000 行) / 质押 逐日探测 end_date /
      分红 按交易日 / 解禁 按解禁日逐日取东方财富解禁表（更新窗口 + 未来 30 天），Tushare 只补充股东明细/ 业绩预告 按自然日（有断点）。
    today 是「今天」（YYYY-MM-DD），用于确定解禁刷新窗口；默认取当前日期。
    """
    by_code: dict = defaultdict(list)
    stats = {"reduce": 0, "pledge": 0, "dividend": 0, "buyback": 0, "unlock": 0, "forecast": 0, "fail": 0}

    _log("  E2 批量: 减持（按月）...")
    for s, e in _month_segments(start, end):
        try:
            df = _api_call(pro.stk_holdertrade, "stk_holdertrade",
                           start_date=_digits(s), end_date=_digits(e))
            evs = _reduce_events_from_df(df)
            _merge_events(by_code, evs)
            stats["reduce"] += len(evs)
        except Exception as ex:
            logger.warning(f"减持批量 {s}~{e} 失败: {ex}")
            stats["fail"] += 1

    _log("  E2 批量: 回购（按周）...")
    rep_events = []
    for s, e in _week_segments(start, end):
        try:
            df = _api_call(pro.repurchase, "repurchase",
                           start_date=_digits(s), end_date=_digits(e))
            rep_events += _repurchase_events_from_df(df, start, end)
        except Exception as ex:
            logger.warning(f"回购批量 {s}~{e} 失败: {ex}")
            stats["fail"] += 1
    rep_events = _limit_per_code(rep_events, repurchase_limit)
    _merge_events(by_code, rep_events)
    stats["buyback"] = len(rep_events)

    _log("  E2 批量: 质押（逐日探测 end_date）...")
    pledge_events = []
    for day in _iter_days(start, end):
        try:
            df = _api_call(pro.pledge_stat, "pledge_stat", end_date=_digits(day))
            pledge_events += _pledge_events_from_df(df)
        except Exception as ex:
            logger.warning(f"质押批量 {day} 失败: {ex}")
            stats["fail"] += 1
    pledge_events = _limit_per_code(pledge_events, pledge_limit)
    _merge_events(by_code, pledge_events)
    stats["pledge"] = len(pledge_events)

    _log("  E2 批量: 分红（按交易日）...")
    dividend_events = []
    for day in _trade_days(pro, start, end):
        try:
            df = _api_call(pro.dividend, "dividend", ann_date=day)
            dividend_events += _dividend_events_from_df(df)
        except Exception as ex:
            logger.warning(f"分红批量 {day} 失败: {ex}")
            stats["fail"] += 1
    dividend_events = _limit_per_code(dividend_events, dividend_limit)
    _merge_events(by_code, dividend_events)
    stats["dividend"] = len(dividend_events)

    today = today or datetime.now()
    if hasattr(today, "strftime"):
        today = today.strftime(_FMT_DASH)
    _log("  E2 批量: 解禁（更新窗口内及未来 30 天，按解禁日逐日）...")
    unlock_events, fails = _collect_unlock_batch(pro, start, end, today)
    _merge_events(by_code, unlock_events)
    stats["unlock"] = len(unlock_events)
    stats["fail"] += fails

    _log("  E2 批量: 业绩预告（按自然日，自断点起）...")
    forecast_events, fails = _collect_forecast_batch(pro, start, end)
    _merge_events(by_code, forecast_events)
    stats["forecast"] = len(forecast_events)
    stats["fail"] += fails

    return by_code, stats


def _download_corp_events_per_stock(pro, codes: list, start: str, end: str,
                                    pledge_limit: int, dividend_limit: int,
                                    repurchase_limit: int) -> dict:
    """指定股票逐只下载（带限流；4 个接口全部计入失败统计）。"""
    from data.store_events import save_corp_events

    result = {"reduce": 0, "pledge": 0, "dividend": 0, "buyback": 0, "unlock": 0, "forecast": 0, "fail": 0}
    total = len(codes)
    for i, ts_code in enumerate(codes):
        code6 = ts_code.split(".")[0]
        events = []
        for name, fn in (
            ("reduce", lambda c=ts_code: _fetch_reduce(c, start, end)),
            ("buyback", lambda c=ts_code: _fetch_repurchase(c, start, end, repurchase_limit)),
            ("pledge", lambda c=ts_code: _fetch_pledge(c, pledge_limit)),
            ("dividend", lambda c=ts_code: _fetch_dividend(c, dividend_limit)),
            ("unlock", lambda c=ts_code: _fetch_unlock(c)),
            ("forecast", lambda c=ts_code: _fetch_forecast(c)),
        ):
            try:
                ev = fn()
                if ev:
                    events += ev
                    result[name] += len(ev)
            except Exception as e:
                logger.debug(f"{ts_code} {name} 失败: {e}")
                result["fail"] += 1
        if events:
            save_corp_events(code6, events)
        if (i + 1) % 100 == 0 or (i + 1) == total:
            _log(f"  E2进度: {i+1}/{total}  减持{result['reduce']} 质押{result['pledge']} "
                 f"分红{result['dividend']} 回购{result['buyback']} 解禁{result['unlock']} "
                 f"预告{result['forecast']} 失败{result['fail']}")
    return result


def download_all_corp_events(codes: list = None,
                              start: str = "2024-01-01",
                              end: str = None) -> dict:
    """下载企业事件：减持/质押/分红/回购/解禁/业绩预告。

    codes=None 时按日期批量（一次覆盖全市场，约百余次调用）；
    指定 codes 时逐只补齐（带每接口限流）。
    """
    end = end or datetime.now().strftime(_FMT_DASH)

    # 增量更新（短时间范围）时质押只取最近26条，全量初始化取52条
    is_incremental = start >= (datetime.now() - timedelta(days=730)).strftime(_FMT_DASH)
    pledge_limit = 26 if is_incremental else 52
    dividend_limit = 10 if is_incremental else 20
    repurchase_limit = 10 if is_incremental else 20

    pro = _get_pro()

    if codes is not None:
        _log(f"E2 企业事件下载（指定 {len(codes)} 只）: {start} ~ {end}")
        result = _download_corp_events_per_stock(
            pro, codes, start, end, pledge_limit, dividend_limit, repurchase_limit)
        _log(f"E2完成: 减持{result['reduce']} 质押{result['pledge']} "
             f"分红{result['dividend']} 回购{result['buyback']} 失败{result['fail']}")
        return result

    _log(f"E2 企业事件下载（全市场·按日期批量）: {start} ~ {end}")
    by_code, result = _collect_corp_events_batch(
        pro, start, end, pledge_limit, dividend_limit, repurchase_limit)
    from data.store_events import save_corp_events
    for code6, evs in by_code.items():
        save_corp_events(code6, evs)
    _log(f"E2完成: 减持{result['reduce']} 质押{result['pledge']} "
         f"分红{result['dividend']} 回购{result['buyback']} 失败{result['fail']} "
         f"覆盖{len(by_code)}只")
    return result


def _fmt_date(val) -> Optional[str]:
    """把 Tushare 的 YYYYMMDD 转为 YYYY-MM-DD，NaN/None 返回 None"""
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return None
    s = str(val).strip()
    if len(s) == 8 and s.isdigit():
        return f"{s[:4]}-{s[4:6]}-{s[6:]}"
    return s if s and s != "nan" else None


def _fmt_float(val) -> Optional[float]:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return None
    return float(val)


def _get_pro():
    import os
    import tushare as ts
    token = os.getenv("TUSHARE_TOKEN", "")
    if not token:
        env_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), ".env")
        if os.path.exists(env_path):
            for line in open(env_path, encoding="utf-8"):
                if line.startswith("TUSHARE_TOKEN="):
                    token = line.strip().split("=", 1)[1]
                    break
    if not token:
        raise RuntimeError("TUSHARE_TOKEN 未配置")
    ts.set_token(token)
    return ts.pro_api()


def _fetch_reduce(ts_code: str, start: str, end: str) -> list:
    """大股东增减持计划 (Tushare stk_holdertrade)"""
    pro = _get_pro()
    df = _api_call(pro.stk_holdertrade, "stk_holdertrade",
                   ts_code=ts_code, start_date=_digits(start), end_date=_digits(end))
    return _reduce_events_from_df(df)


def _fetch_pledge(ts_code: str, max_records: int = 52) -> list:
    """股权质押统计 (Tushare pledge_stat)，最多保留最新 max_records 条"""
    pro = _get_pro()
    df = _api_call(pro.pledge_stat, "pledge_stat", ts_code=ts_code)
    if df is None or df.empty:
        return []
    df = df.sort_values("end_date", ascending=False).head(max_records)
    return _pledge_events_from_df(df)


def _fetch_repurchase(ts_code: str, start: str, end: str, max_records: int = 20) -> list:
    """股票回购 (Tushare repurchase)，只保留公告日在 [start,end] 的最新 max_records 条。"""
    pro = _get_pro()
    df = _api_call(pro.repurchase, "repurchase",
                   ts_code=ts_code, start_date=_digits(start), end_date=_digits(end))
    events = _repurchase_events_from_df(df, start, end)
    events.sort(key=lambda e: e["date"], reverse=True)
    return events[:max_records]


def _fetch_dividend(ts_code: str, max_records: int = 20) -> list:
    """分红送转 (Tushare dividend)，最多保留最新 max_records 条"""
    pro = _get_pro()
    df = _api_call(pro.dividend, "dividend", ts_code=ts_code)
    if df is None or df.empty:
        return []
    df = df.sort_values("ann_date", ascending=False).head(max_records)
    return _dividend_events_from_df(df)


def _fetch_unlock(ts_code: str, max_records: int = 10) -> list:
    """限售股解禁：取该股在东方财富解禁表中的全部批次，保留解禁日最新的 max_records 条。"""
    code = ts_code.split(".")[0]
    events = _unlock_events_from_em(_em_lift_stage(f'(SECURITY_CODE="{code}")'))
    return sorted(events, key=lambda e: e["date"], reverse=True)[:max_records]


def _fetch_forecast(ts_code: str, max_records: int = 10) -> list:
    """业绩预告 (Tushare forecast)，保留公告日最新的 max_records 条。"""
    pro = _get_pro()
    events = _forecast_events_from_df(_api_call(pro.forecast, "forecast", ts_code=ts_code))
    return sorted(events, key=lambda e: e["date"], reverse=True)[:max_records]


def init_events(year: int = None) -> None:
    """初始化事件域全量数据"""
    year = year or datetime.now().year

    _log("=" * 55)
    _log("Events 域初始化")
    _log("=" * 55)

    _log(f"[1/2] 生成 E1 定期事件日历 ({year}年)...")
    build_calendar(year)

    _log("[2/2] 下载 E2 企业事件（减持/质押/分红）...")
    download_all_corp_events()

    _log("Events 域初始化完成！")


def update_events(codes: list = None) -> None:
    """增量更新事件数据。

    :param codes: 指定股票代码（带/不带后缀均可）；None 表示全市场。
    """
    _log("Events 域增量更新...")

    # E1：每季度补充下次季度的宏观事件（预发布确认日期）
    _log("[1/2] 补充 E1 事件日历...")
    today = datetime.now()
    # 如果快季度末了，预生成下季度 macro 事件
    year = today.year
    build_calendar(year)
    build_calendar(year + 1)

    # E2：下载最近3个月的增减持/分红/回购
    start_90 = (today - timedelta(days=90)).strftime(_FMT_DASH)
    end_today = today.strftime(_FMT_DASH)
    if codes:
        codes = [stock_ts_code(c) for c in codes]   # 已带后缀的输入幂等
        _log(f"[2/2] 更新 E2 企业事件（近3月，指定 {len(codes)} 只）...")
    else:
        _log("[2/2] 更新 E2 企业事件（近3月，全市场）...")
    download_all_corp_events(codes=codes, start=start_90, end=end_today)

    _log("Events 域更新完成！")