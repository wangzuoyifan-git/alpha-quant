"""
财务原始科目存储层（docs/data.md 2.11）

fundamental 域（store_fundamental）存的是财务分析**比率**，没有绝对值科目；
本层存放 Tushare 三张报表的原始科目，供营收体量、资本开支率、自由现金流、
单季增速等衍生计算使用。

目录结构:
  data/finstmt/{data_type}/{code}.parquet
    data_type: income / cashflow / fina
    code: 6 位纯数字

行契约:
  index      end_date（报告期，DatetimeIndex，可重复——同一报告期可有多个版本）
  ann_date   公告日（缺失表示来源未给出，时点读取时视为不可见）
  f_ann_date 实际公告日
  update_flag 0=原始报表 1=调整后报表
  其余列为各类型的科目（见 docs/data.md 2.11）

同一 (end_date, ann_date, update_flag) 视为同一版本，写入时去重。
"""
import logging
from pathlib import Path
from typing import Optional

import pandas as pd

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).parent / "finstmt"
VALID_TYPES = ("income", "cashflow", "fina")
KEY = ["ann_date", "update_flag"]
_EPOCH = pd.Timestamp("1970-01-01")


def _base() -> Path:
    BASE_DIR.mkdir(parents=True, exist_ok=True)
    return BASE_DIR


def _path(code: str, data_type: str) -> Path:
    if data_type not in VALID_TYPES:
        raise ValueError(f"data_type 必须是 {VALID_TYPES} 之一，got: {data_type}")
    return _base() / data_type / f"{str(code).split('.')[0]}.parquet"


def _normalize(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    if "end_date" in out.columns:                       # Tushare 原始返回：列为 end_date 字符串
        out["end_date"] = pd.to_datetime(out["end_date"], format="%Y%m%d", errors="coerce")
        out = out.dropna(subset=["end_date"]).set_index("end_date")
    else:
        out.index = pd.to_datetime(out.index, errors="coerce")
        out = out[out.index.notna()]
    out.index.name = "end_date"
    out = out.drop(columns=["ts_code"], errors="ignore")      # 与文件名重复，且为文本列
    for c in ("ann_date", "f_ann_date"):
        if c in out.columns:
            out[c] = pd.to_datetime(out[c], format="%Y%m%d", errors="coerce")
    if "update_flag" in out.columns:
        out["update_flag"] = pd.to_numeric(out["update_flag"], errors="coerce").astype("Int64")
    for c in out.columns:
        if c not in ("ann_date", "f_ann_date", "update_flag"):
            out[c] = pd.to_numeric(out[c], errors="coerce")
    return out


def _version_key(df: pd.DataFrame) -> pd.DataFrame:
    """同一报告期内区分版本的排序键：公告日（缺失视为最早）、调整标记。"""
    return pd.DataFrame({
        "_a": df["ann_date"].fillna(_EPOCH) if "ann_date" in df else _EPOCH,
        "_f": pd.to_numeric(df["update_flag"], errors="coerce").fillna(0).astype(int)
        if "update_flag" in df else 0,
    }, index=df.index)


def _latest_per_period(df: pd.DataFrame) -> pd.DataFrame:
    order = _version_key(df).assign(_pos=range(len(df))).sort_values(["_a", "_f", "_pos"])
    keep = order.groupby(df.index.values)["_pos"].max().to_numpy()
    return df.iloc[keep].sort_index()


def _duplicated(df: pd.DataFrame) -> pd.Series:
    """(报告期, ann_date, update_flag) 是否与前面某行重复，保留后出现的。"""
    k = _version_key(df)
    return pd.DataFrame({"a": k["_a"].to_numpy(), "f": k["_f"].to_numpy()},
                        index=df.index).duplicated()


def save(code: str, df: pd.DataFrame, data_type: str) -> None:
    """写入一只股票的某类报表；按 (end_date, ann_date, update_flag) 去重，保留全部历史版本。"""
    p = _path(code, data_type)
    if df is None or df.empty:
        return
    new = _normalize(df)
    if p.exists():
        old = pd.read_parquet(p, engine="pyarrow")
        old.index = pd.to_datetime(old.index)
        old.index.name = "end_date"
        for c in ("ann_date", "f_ann_date"):
            if c in old.columns:
                old[c] = pd.to_datetime(old[c])
        merged = pd.concat([old, new])
    else:
        merged = new
    p.parent.mkdir(parents=True, exist_ok=True)
    merged[~_duplicated(merged)].sort_index().to_parquet(p, engine="pyarrow", compression="snappy")
    logger.debug("finstmt/%s/%s 已保存: %d 行", data_type, code, len(merged))


def load(code: str, data_type: str, as_of: Optional[str] = None) -> Optional[pd.DataFrame]:
    """读取一只股票的某类报表。

    as_of=None：每个报告期返回最新版本（含公告日未知的行）。
    as_of='YYYY-MM-DD'：**时点正确**读取——每个报告期只返回该日已公告的版本中公告日最晚的一行，
    公告日相同的取调整后版本；公告日缺失或晚于 as_of 的行不可见。
    """
    p = _path(code, data_type)
    if not p.exists():
        return None
    df = pd.read_parquet(p, engine="pyarrow")
    df.index = pd.to_datetime(df.index)
    df.index.name = "end_date"
    if df.empty:
        return None
    if "ann_date" not in df.columns:
        return df.sort_index()
    if as_of is not None:
        as_of_ts = pd.Timestamp(as_of)
        df = df[df["ann_date"].notna() & (df["ann_date"] <= as_of_ts)]
        if df.empty:
            return None
    return _latest_per_period(df)


def exists(code: str, data_type: str) -> bool:
    try:
        return _path(code, data_type).exists()
    except ValueError:
        return False


def last_date(code: str, data_type: str) -> Optional[str]:
    """最新报告期 'YYYY-MM-DD'，无数据返回 None（按全部版本取最大报告期）。"""
    df = load(code, data_type)
    if df is None or df.empty:
        return None
    return df.index.max().strftime("%Y-%m-%d")


def list_codes(data_type: str) -> list:
    """返回某类型已下载的 6 位代码列表（升序）。"""
    d = _base() / data_type
    if not d.exists():
        return []
    return sorted(p.stem for p in d.glob("*.parquet"))


def stats() -> dict:
    """各类型已下载的股票数。"""
    return {t: len(list_codes(t)) for t in VALID_TYPES}
