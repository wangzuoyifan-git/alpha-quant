"""统一实时取数层：腾讯公开行情 + 东方财富 push2 系列，带超时/重试/降级。

全部为免鉴权公开 HTTP 接口，无需 Token、无需付费。
每个返回值都带 source / fetched_at，供上层标注来源与时点。
"""
from __future__ import annotations

import json
import time as _time
from datetime import datetime
from typing import Any

import requests

from config.settings import INTRADAY
from .session import now_bj, parse_tx_market_status

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AlphaQuant/1.0"
EM_UT = "fa5fd1943c7b386f172d6893dbfba10b"       # kline / fflow
EM_UT_CLIST = "bd1d9ddb04089700cf9c27f6f7426281"  # clist
EM_UT_POOL = "7eea3edcaed734bea9cbfc24409ed989"   # 涨停/炸板池

HOST = {
    "em_kline": "https://push2his.eastmoney.com/api/qt/stock/kline/get",
    "em_clist": "https://push2.eastmoney.com/api/qt/clist/get",
    "em_zt": "https://push2ex.eastmoney.com/getTopicZTPool",
    "em_zb": "https://push2ex.eastmoney.com/getTopicZBPool",
    "em_fflow_min": "https://push2.eastmoney.com/api/qt/stock/fflow/kline/get",
    "em_fflow_day": "https://push2his.eastmoney.com/api/qt/stock/fflow/daykline/get",
    "tx_quote": "https://qt.gtimg.cn/q",
    "tx_minute": "https://web.ifzq.gtimg.cn/appstock/app/minute/query",
    "tx_kline": "https://ifzq.gtimg.cn/appstock/app/kline/mkline",
}

# 公开的公告来源标识，输出时统一引用
SOURCE_LABEL = {
    "em": "东方财富 push2 公开行情接口",
    "tx": "腾讯行情公开接口（qt.gtimg.cn / ifzq.gtimg.cn）",
    "local": "本地日线库 data/market",
}


class SourceError(RuntimeError):
    pass


def _http(url: str, params: dict | None = None, *, timeout: float | None = None,
          retry: int | None = None, gbk: bool = False) -> str:
    timeout = INTRADAY["timeout"] if timeout is None else timeout
    retry = INTRADAY["retry"] if retry is None else retry
    last = None
    headers = {"User-Agent": UA, "Referer": "https://quote.eastmoney.com/"}
    for i in range(retry + 1):
        try:
            r = requests.get(url, params=params, timeout=timeout, headers=headers)
            r.raise_for_status()
            if gbk:
                r.encoding = "gbk"
            return r.text
        except Exception as e:  # noqa: BLE001 - 网络层统一降级
            last = e
            if i < retry:
                _time.sleep(0.4 * (i + 1))
    raise SourceError(f"请求失败 {url}: {type(last).__name__}: {last}")


def _json(url: str, params: dict | None = None, **kw) -> dict:
    txt = _http(url, params, **kw)
    try:
        return json.loads(txt)
    except json.JSONDecodeError as e:
        raise SourceError(f"响应非 JSON: {url}: {txt[:120]}") from e


def stamp(source: str) -> dict:
    return {"source": SOURCE_LABEL.get(source, source),
            "fetched_at": now_bj().strftime("%Y-%m-%d %H:%M:%S")}


# ---------------------------------------------------------------- 代码转换
def guess_secid(code: str, market: str = "cn") -> str:
    """把用户代码转成东财 secid。已带 '.' 的原样返回。"""
    c = code.strip().upper()
    if "." in c and c.split(".")[0].isdigit():
        return c
    if market == "hk":
        return f"116.{c.zfill(5)}"
    if c.startswith(("6", "9")):
        return f"1.{c}"
    return f"0.{c}"


def tx_code(code: str, market: str = "cn") -> str:
    c = code.strip().lower()
    if c.startswith(("sh", "sz", "hk")):
        return c
    if market == "hk":
        return "hk" + (c.zfill(5) if c.isdigit() else c.upper())
    return ("sh" if c.startswith(("6", "9")) else "sz") + c.zfill(6)


def em_index_secid(name: str) -> str:
    return {
        "000001": "1.000001", "399106": "0.399106", "399001": "0.399001",
        "000688": "1.000688", "399006": "0.399006",
    }.get(name, guess_secid(name))


# ---------------------------------------------------------------- 东财分钟/日K
def em_kline(secid: str, klt: int = 5, lmt: int = 1500,
             fqt: int = 1) -> list[dict]:
    """东财 K 线。klt: 1/5/15/30/60/101(日)。字段为
    [时间,开,收,高,低,成交量,成交额,振幅]。时间戳为 K 线结束时刻。"""
    d = _json(HOST["em_kline"], {
        "secid": secid, "ut": EM_UT,
        "fields1": "f1,f2,f3,f4,f5,f6",
        "fields2": "f51,f52,f53,f54,f55,f56,f57,f58",
        "klt": klt, "fqt": fqt, "end": "20500101", "lmt": lmt,
    })
    data = d.get("data") or {}
    rows = []
    for line in data.get("klines") or []:
        p = line.split(",")
        if len(p) < 7:
            continue
        try:
            rows.append({
                "time": p[0], "date": p[0][:10],
                "open": float(p[1]), "close": float(p[2]),
                "high": float(p[3]), "low": float(p[4]),
                "volume": float(p[5]), "amount": float(p[6]),
                "amplitude": float(p[7]) if len(p) > 7 else None,
            })
        except ValueError:
            continue
    return rows


# ---------------------------------------------------------------- 东财板块快照
def em_board_list(kind: str = "industry") -> list[dict]:
    """行业板块 t:2 / 概念板块 t:3。返回 [{code,name}]。"""
    fs = "m:90+t:2" if kind == "industry" else "m:90+t:3"
    out, page = [], 1
    while page <= 6:
        d = _json(HOST["em_clist"], {
            "pn": page, "pz": 100, "po": 1, "np": 1, "ut": EM_UT_CLIST,
            "fltt": 2, "invt": 2, "fid": "f3", "fs": fs,
            "fields": "f12,f14,f3,f62",
        })
        diff = (d.get("data") or {}).get("diff") or []
        for x in diff:
            out.append({"code": x.get("f12"), "name": x.get("f14")})
        if len(diff) < 100:
            break
        page += 1
    return out


def em_constituents(board: str, pz: int = 600) -> list[dict]:
    """板块成分股快照。盘前 f2/f3/f6/f17/f62 为 '-'，属正常（尚未开盘）。"""
    fs = board if board.startswith(("b:", "m:")) else f"b:{board}"
    fields = ("f12,f14,f2,f3,f6,f17,f18,f20,f21,f8,f10,"
              "f62,f184,f66,f72,f78,f84")
    d = _json(HOST["em_clist"], {
        "pn": 1, "pz": pz, "po": 1, "np": 1, "ut": EM_UT_CLIST,
        "fltt": 2, "invt": 2, "fid": "f3", "fs": fs, "fields": fields,
    })
    data = d.get("data") or {}
    return [x for x in (data.get("diff") or [])]


def _num(v) -> float | None:
    try:
        if v in ("-", "", None):
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- 涨停/炸板池
def em_zt_pool(date: str, pagesize: int = 600) -> list[dict]:
    """涨停池。date=YYYYMMDD。字段 fund=封单额(元), ltsz=流通市值(元),
    amount=成交额(元), zbc=炸板次数, fbt/lbt=首封/末封时间, hybk=所属行业。"""
    d = _json(HOST["em_zt"], {
        "ut": EM_UT_POOL, "dpt": "wz.ztzt", "Pageindex": 0,
        "pagesize": pagesize, "sort": "fbt:asc", "date": date.replace("-", ""),
    })
    data = d.get("data") or {}
    return [x for x in (data.get("pool") or [])]


def em_zb_pool(date: str, pagesize: int = 600) -> list[dict]:
    """炸板池（曾触板但未封住）。"""
    d = _json(HOST["em_zb"], {
        "ut": EM_UT_POOL, "dpt": "wz.ztzt", "Pageindex": 0,
        "pagesize": pagesize, "sort": "fbt:asc", "date": date.replace("-", ""),
    })
    data = d.get("data") or {}
    return [x for x in (data.get("pool") or [])]


# ---------------------------------------------------------------- 资金流
FFLOW_COLS = ["主力净额", "小单净额", "中单净额", "大单净额", "超大单净额",
              "主力净占比", "小单占比", "中单占比", "大单占比", "超大单占比"]


def em_fflow_minute(secid: str) -> list[dict]:
    """当日分时资金流（累计值，单位元）。盘前返回空属正常。"""
    d = _json(HOST["em_fflow_min"], {
        "secid": secid, "ut": EM_UT, "lmt": 0, "klt": 1,
        "fields1": "f1,f2,f3,f7",
        "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61,f62,f63",
    })
    data = d.get("data") or {}
    rows = []
    for line in data.get("klines") or []:
        p = line.split(",")
        if len(p) < 6:
            continue
        row = {"time": p[0]}
        for i, col in enumerate(FFLOW_COLS, start=1):
            row[col] = _num(p[i]) if i < len(p) else None
        rows.append(row)
    return rows


def em_fflow_daily(secid: str, lmt: int = 20) -> list[dict]:
    """日频资金流历史（单位元）。"""
    d = _json(HOST["em_fflow_day"], {
        "secid": secid, "ut": EM_UT, "lmt": lmt, "klt": 101,
        "fields1": "f1,f2,f3,f7",
        "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61,f62,f63,f64,f65",
    })
    data = d.get("data") or {}
    rows = []
    for line in data.get("klines") or []:
        p = line.split(",")
        if len(p) < 6:
            continue
        row = {"date": p[0]}
        for i, col in enumerate(FFLOW_COLS, start=1):
            row[col] = _num(p[i]) if i < len(p) else None
        rows.append(row)
    return rows


# ---------------------------------------------------------------- 腾讯行情
def tx_quote(codes: list[str]) -> dict[str, dict]:
    """腾讯实时快照，如 ['sh600519','hk00700']。
    返回 {code: {name, price, preclose, open, high, low, volume, amount,
                 pct_chg, bid1, bid1_vol, ask1, ask1_vol, limit_up,
                 limit_down, float_mv, time}}。
    注意 A股成交额字段单位为万元，港股为元，已统一换算为元。"""
    q = ",".join(codes)
    txt = _http(f"{HOST['tx_quote']}={q}", gbk=True)
    out = {}
    for seg in txt.strip().split(";"):
        seg = seg.strip()
        if not seg.startswith("v_") or "=" not in seg:
            continue
        key, _, val = seg.partition("=")
        key = key[2:]
        arr = val.strip().strip('"').split("~")
        if len(arr) < 40:
            continue
        hk = key.startswith("hk")
        try:
            amount = float(arr[37]) * (1.0 if hk else 10000.0)
            out[key] = {
                "name": arr[1], "code": arr[2],
                "price": _num(arr[3]), "preclose": _num(arr[4]),
                "open": _num(arr[5]), "high": _num(arr[33]),
                "low": _num(arr[34]), "volume": _num(arr[6]),
                "amount": amount,
                "pct_chg": _num(arr[32]),
                "bid1": _num(arr[9]), "bid1_vol": _num(arr[10]),
                "ask1": _num(arr[19]), "ask1_vol": _num(arr[20]),
                "limit_up": _num(arr[47]) if len(arr) > 47 else None,
                "limit_down": _num(arr[48]) if len(arr) > 48 else None,
                "float_mv": _num(arr[44]) * 1e8 if _num(arr[44]) else None,
                "time": arr[30],
            }
        except (ValueError, IndexError):
            continue
    return out


def tx_minute(code: str) -> dict:
    """腾讯分时：累计成交量/累计成交额（不是每分钟增量！）。
    返回 {date, rows:[{time,price,cum_volume,cum_amount}], market_status, qt}。"""
    d = _json(HOST["tx_minute"], {"code": code})
    node = (d.get("data") or {}).get(code) or {}
    inner = node.get("data") or {}
    rows = []
    for line in inner.get("data") or []:
        p = line.split()
        if len(p) < 4:
            continue
        rows.append({"time": p[0], "price": _num(p[1]),
                     "cum_volume": _num(p[2]), "cum_amount": _num(p[3])})
    market_raw = ((node.get("qt") or {}).get("market") or [""])[0]
    return {"date": inner.get("date"), "rows": rows,
            "market_status_raw": market_raw,
            "market_status": parse_tx_market_status(market_raw)}


def tx_mkline(code: str, period: str = "m5", n: int = 320) -> list[dict]:
    """腾讯分钟K线（备用通道）。period: m1/m5/m15/m30/m60。"""
    d = _json(HOST["tx_kline"], {"param": f"{code},{period},,{n}"})
    node = (d.get("data") or {}).get(code) or {}
    arr = node.get(period) or node.get("data") or []
    rows = []
    for p in arr:
        if not isinstance(p, (list, tuple)) or len(p) < 6:
            continue
        rows.append({"time": str(p[0]), "open": _num(p[1]), "close": _num(p[2]),
                     "high": _num(p[3]), "low": _num(p[4]),
                     "volume": _num(p[5]),
                     "amount": _num(p[6]) if len(p) > 6 else None})
    return rows


def probe() -> dict:
    """通道自检：逐个探测关键接口可用性（不写入任何数据）。"""
    result = {}
    checks = [
        ("tx_quote", lambda: len(tx_quote(["sh600519", "hk00700"]))),
        ("tx_minute", lambda: len(tx_minute("sh600519")["rows"])),
        ("em_kline", lambda: len(em_kline("1.000001", 5, 10))),
        ("em_clist", lambda: len(em_constituents("BK0447", 3))),
        ("em_zt", lambda: len(em_zt_pool("20261127", 3))),
        ("em_fflow_day", lambda: len(em_fflow_daily("1.600519", 3))),
    ]
    for name, fn in checks:
        try:
            result[name] = {"ok": True, "rows": fn()}
        except Exception as e:  # noqa: BLE001
            result[name] = {"ok": False, "error": f"{type(e).__name__}: {e}"}
    return result
