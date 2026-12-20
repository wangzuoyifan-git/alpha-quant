"""
analyst 域存储层：卖方盈利预测明细（长表）。契约见 docs/data.md 2.10。

文件: data/analyst/report_rc.parquet
主键: (code, report_date, org_name, quarter) —— 同一份研报以最新内容为准

数据限制（实测）：Tushare report_rc 限频 1 次/分钟；单日批量只覆盖约 26 只股票，
本域不是全市场一致预期，使用时必须报告覆盖率。
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd

from data.symbols import norm_code6

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).parent / "analyst"

KEY = ["code", "report_date", "org_name", "quarter"]
COLS = KEY + ["eps", "np", "tp", "rating", "pe", "roe", "max_price", "min_price"]
_NUM = ["eps", "np", "tp", "pe", "roe", "max_price", "min_price"]


def _path() -> Path:
    return BASE_DIR / "report_rc.parquet"


def _to_yyyymmdd(v) -> str:
    s = str(v).strip()
    if s.endswith(".0"):
        s = s[:-2]
    if len(s) == 8 and s.isdigit():
        return s
    t = pd.to_datetime(s, errors="coerce")
    return "" if pd.isna(t) else t.strftime("%Y%m%d")


def normalize(df: pd.DataFrame) -> pd.DataFrame:
    """Tushare report_rc 原始表 → 标准长表（列顺序固定，缺失列补 NaN）。"""
    if df is None or df.empty:
        return pd.DataFrame(columns=COLS)
    src = df.copy()
    if "ts_code" in src.columns:
        src["code"] = src["ts_code"].map(norm_code6)
    src["report_date"] = src["report_date"].map(_to_yyyymmdd)
    if "quarter" in src.columns:
        src["quarter"] = src["quarter"].astype(str)
    for c in _NUM:
        if c in src.columns:
            src[c] = pd.to_numeric(src[c], errors="coerce")
    for c in COLS:
        if c not in src.columns:
            src[c] = np.nan
    out = src[COLS].copy()
    out = out[out["report_date"] != ""]
    return out.reset_index(drop=True)


def save(df: pd.DataFrame) -> None:
    """追加去重：同一 (code, report_date, org_name, quarter) 保留最新一条。"""
    std = normalize(df)
    if std.empty:
        return
    existing = load()
    if existing is not None and not existing.empty:
        std = pd.concat([existing, std], ignore_index=True)
    std = std.drop_duplicates(subset=KEY, keep="last").reset_index(drop=True)
    BASE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = Path(str(_path()) + ".tmp")
    std.to_parquet(tmp, engine="pyarrow", compression="snappy")
    tmp.replace(_path())
    logger.debug(f"analyst/report_rc 已保存: {len(std)} 行")


def load(start: Optional[str] = None, end: Optional[str] = None,
         codes: Optional[list] = None) -> Optional[pd.DataFrame]:
    p = _path()
    if not p.exists():
        return None
    df = pd.read_parquet(p, engine="pyarrow")
    if df.empty:
        return None
    if codes:
        df = df[df["code"].isin([norm_code6(c) for c in codes])]
    if start:
        df = df[df["report_date"] >= _to_yyyymmdd(start)]
    if end:
        df = df[df["report_date"] <= _to_yyyymmdd(end)]
    return df.reset_index(drop=True) if not df.empty else None


def last_date() -> Optional[str]:
    df = load()
    if df is None:
        return None
    m = df["report_date"].max()
    return None if not m else f"{m[:4]}-{m[4:6]}-{m[6:]}"


def exists() -> bool:
    return _path().exists()
