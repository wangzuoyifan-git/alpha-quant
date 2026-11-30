"""盘中快照的本地持久化（SQLite，标准库，无新增依赖）。

东财分钟 K 线接口有约 1488 根硬上限（≈31 个交易日），历史比对要突破这个
窗口只能靠每日落盘累积。本模块负责累积，并保证重复运行幂等。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from config.settings import INTRADAY, ROOT_DIR
from .session import now_bj

DB_DIR = Path(INTRADAY.get("db_dir") or (Path(ROOT_DIR) / "data" / "intraday"))
DB_PATH = DB_DIR / "history.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS open_volume (
    trade_date   TEXT NOT NULL,
    market       TEXT NOT NULL,
    secid        TEXT NOT NULL,
    minute_offset INTEGER NOT NULL,
    cum_amount   REAL,
    cum_volume   REAL,
    source       TEXT,
    updated_at   TEXT,
    PRIMARY KEY (trade_date, market, secid, minute_offset)
);
CREATE TABLE IF NOT EXISTS zt_daily (
    trade_date TEXT NOT NULL,
    code       TEXT NOT NULL,
    status     TEXT NOT NULL,
    board      TEXT,
    name       TEXT,
    fund       REAL,
    ltsz       REAL,
    amount     REAL,
    zbc        INTEGER,
    fbt        TEXT,
    lbt        TEXT,
    industry   TEXT,
    updated_at TEXT,
    PRIMARY KEY (trade_date, code, status)
);
CREATE TABLE IF NOT EXISTS sector_daily (
    trade_date   TEXT NOT NULL,
    board        TEXT NOT NULL,
    metric       TEXT NOT NULL,
    value        REAL,
    sample_size  INTEGER,
    source       TEXT,
    updated_at   TEXT,
    PRIMARY KEY (trade_date, board, metric)
);
CREATE INDEX IF NOT EXISTS idx_ov_date ON open_volume(trade_date, market);
CREATE INDEX IF NOT EXISTS idx_zt_date ON zt_daily(trade_date, status);
CREATE INDEX IF NOT EXISTS idx_sd_date ON sector_daily(board, metric, trade_date);
"""


def connect() -> sqlite3.Connection:
    DB_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH, timeout=15)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    return con


def _now() -> str:
    return now_bj().strftime("%Y-%m-%d %H:%M:%S")


# ------------------------------------------------------------ 开盘半小时量
def save_open_volume(rows: list[dict]) -> int:
    """rows: {trade_date,market,secid,minute_offset,cum_amount,cum_volume,source}"""
    if not rows:
        return 0
    with connect() as con:
        con.executemany(
            """INSERT OR REPLACE INTO open_volume
               (trade_date,market,secid,minute_offset,cum_amount,cum_volume,source,updated_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            [(r["trade_date"], r["market"], r["secid"], int(r["minute_offset"]),
              r.get("cum_amount"), r.get("cum_volume"), r.get("source", ""), _now())
             for r in rows],
        )
    return len(rows)


def load_open_volume(market: str, secid: str | None = None,
                     before: str | None = None, limit: int = 250) -> list[dict]:
    sql = "SELECT * FROM open_volume WHERE market=?"
    args: list = [market]
    if secid:
        sql += " AND secid=?"
        args.append(secid)
    if before:
        sql += " AND trade_date<?"
        args.append(before.replace("-", ""))
    sql += " ORDER BY trade_date DESC, minute_offset DESC LIMIT ?"
    args.append(limit)
    with connect() as con:
        return [dict(r) for r in con.execute(sql, args).fetchall()]


# ------------------------------------------------------------ 涨停/炸板池缓存
def save_zt(trade_date: str, status: str, pool: list[dict]) -> int:
    """status: zt(涨停封住) / zb(炸板)。空池不落库，避免把盘前空数据当历史事实。"""
    if not pool:
        return 0
    with connect() as con:
        con.executemany(
            """INSERT OR REPLACE INTO zt_daily
               (trade_date,code,status,board,name,fund,ltsz,amount,zbc,fbt,lbt,industry,updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            [(trade_date.replace("-", ""), str(x.get("c", "")), status,
              "", x.get("n"), x.get("fund"), x.get("ltsz"), x.get("amount"),
              x.get("zbc"), str(x.get("fbt", "")), str(x.get("lbt", "")),
              x.get("hybk"), _now()) for x in pool],
        )
    return len(pool)


def load_zt(trade_date: str, status: str) -> list[dict] | None:
    """已缓存返回列表；未缓存返回 None（区分「无数据」与「当天确实零涨停」）。"""
    with connect() as con:
        rows = con.execute(
            "SELECT * FROM zt_daily WHERE trade_date=? AND status=?",
            (trade_date.replace("-", ""), status),
        ).fetchall()
    return [dict(r) for r in rows] if rows else None


# ------------------------------------------------------------ 板块指标日频
def save_sector_daily(rows: list[dict]) -> int:
    if not rows:
        return 0
    with connect() as con:
        con.executemany(
            """INSERT OR REPLACE INTO sector_daily
               (trade_date,board,metric,value,sample_size,source,updated_at)
               VALUES (?,?,?,?,?,?,?)""",
            [(r["trade_date"].replace("-", ""), r["board"], r["metric"],
              r.get("value"), r.get("sample_size"), r.get("source", ""), _now())
             for r in rows],
        )
    return len(rows)


def load_sector_daily(board: str, metric: str | None = None,
                      limit: int = 120) -> list[dict]:
    sql = "SELECT * FROM sector_daily WHERE board=?"
    args: list = [board]
    if metric:
        sql += " AND metric=?"
        args.append(metric)
    sql += " ORDER BY trade_date DESC LIMIT ?"
    args.append(limit)
    with connect() as con:
        return [dict(r) for r in con.execute(sql, args).fetchall()]


def stats() -> dict:
    with connect() as con:
        out = {}
        for t in ("open_volume", "zt_daily", "sector_daily"):
            out[t] = con.execute(f"SELECT COUNT(*) AS n FROM {t}").fetchone()["n"]
        out["db_path"] = str(DB_PATH)
        out["size_kb"] = round(DB_PATH.stat().st_size / 1024, 1) if DB_PATH.exists() else 0
        return out
