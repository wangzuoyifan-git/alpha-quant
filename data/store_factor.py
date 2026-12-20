"""
factor 域存储层（计算型因子）

台阶二重构后，factor 域专用于"计算/衍生"的因子值（动量/价值/质量等）。
原始资金流数据已迁往 moneyflow 域（store_moneyflow.py）。

目录结构:
  data/factor/
    {factor_name}.parquet            横截面宽表（date x code）
    {factor_name}/{code}.parquet     单标的时序（按代码分片）

两种存储形态，由是否传 ``code`` 决定（契约见 docs/data.md 2.4）：

1. 横截面宽表（``code=None``，因子层标准形态）
   - index 必须是 DatetimeIndex（或含 date 列）；禁止 MultiIndex
   - columns 为 6 位代码；NaN 表示"该日该标的不可得"，不填 0
   - ``save()`` 按 (date, code) 单元格 upsert：新值覆盖旧值，批次未覆盖的单元格保留旧值
   - 需要清空旧值时用 ``replace()``（全量重算）

2. 单标的时序（``code="600519"``）
   - 保持原语义：按日期整行覆盖，columns 任意

接口:
  save(factor_name, df, code=None)
  replace(factor_name, df, code=None)
  load(factor_name, code=None, start=None, end=None, codes=None)
  exists(factor_name, code=None)
  last_date(factor_name, code=None)
"""
import logging
from pathlib import Path
from typing import Optional

import pandas as pd

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).parent / "factor"
BASE_DIR.mkdir(parents=True, exist_ok=True)

# 暂无已知因子类型（台阶二后续填充）
VALID_TYPES: tuple = ()


def _path(factor_name: str, code: Optional[str] = None) -> Path:
    if code:
        return BASE_DIR / factor_name / f"{code}.parquet"
    return BASE_DIR / f"{factor_name}.parquet"


def _normalize_ts(df: pd.DataFrame) -> pd.DataFrame:
    """单标的时序：原归一化逻辑（按日期整行覆盖）"""
    df = df.copy()
    if "date" in df.columns:
        df["date"] = pd.to_datetime(df["date"])
        df = df.set_index("date")
    elif not isinstance(df.index, pd.DatetimeIndex):
        df.index = pd.to_datetime(df.index)
    df.index.name = "date"
    return df


def _normalize_wide(df: pd.DataFrame) -> pd.DataFrame:
    """横截面宽表：严格契约校验。

    明确拒绝 MultiIndex 与非日期索引，不做静默强转——
    ``(date, code)`` 长表必须由调用方先 pivot 成宽表。
    """
    df = df.copy()
    if "date" in df.columns:
        df["date"] = pd.to_datetime(df["date"])
        df = df.set_index("date")
    if isinstance(df.index, pd.MultiIndex):
        raise TypeError(
            "factor 宽表 index 必须是一维 DatetimeIndex，收到 MultiIndex。"
            f"当前 index names={list(df.index.names)}；请先 pivot 成 "
            "index=date / columns=code 的宽表再保存。"
        )
    if not isinstance(df.index, pd.DatetimeIndex):
        try:
            df.index = pd.to_datetime(df.index)
        except (TypeError, ValueError) as exc:
            raise TypeError(
                "factor 宽表 index 必须可转换为 DatetimeIndex，"
                f"收到 {type(df.index).__name__}。"
            ) from exc
    df.index.name = "date"
    df.columns = [str(c) for c in df.columns]
    return df


def _merge_wide(existing: pd.DataFrame, new: pd.DataFrame) -> pd.DataFrame:
    """按 (date, code) 单元格 upsert：new 优先，NaN 处回落到 existing。

    禁止按日期整行覆盖——实测会把本批次未包含的标的静默抹成 NaN。
    """
    return new.combine_first(existing)


def _write(df: pd.DataFrame, p: Path, factor_name: str, code: Optional[str]) -> None:
    df = df.sort_index()
    if code is None:
        df = df.sort_index(axis=1)
    df.to_parquet(p, engine="pyarrow", compression="snappy")
    tag = f"factor/{factor_name}" + (f"[{code}]" if code else "")
    logger.debug(f"{tag} 已保存: {len(df)} 行" + (f" x {len(df.columns)} 列" if code is None else ""))


def save(factor_name: str, df: pd.DataFrame, code: Optional[str] = None) -> None:
    if df is None or df.empty:
        return
    p = _path(factor_name, code)
    p.parent.mkdir(parents=True, exist_ok=True)
    if code is None:
        df = _normalize_wide(df)
        existing = _read_wide(p)
        if existing is not None:
            df = _merge_wide(existing, df)
        _write(df, p, factor_name, code)
        return

    df = _normalize_ts(df)
    existing = load(factor_name, code=code)
    if existing is not None and not existing.empty:
        df = pd.concat([existing, df])
        df = df[~df.index.duplicated(keep="last")]
    _write(df, p, factor_name, code)


def replace(factor_name: str, df: pd.DataFrame, code: Optional[str] = None) -> None:
    """整表覆盖（全量重算后替换）。与 save() 的单元格 upsert 相对。"""
    p = _path(factor_name, code)
    if df is None or df.empty:
        if p.exists():
            p.unlink()
        return
    p.parent.mkdir(parents=True, exist_ok=True)
    if code is None:
        df = _normalize_wide(df)
    else:
        df = _normalize_ts(df)
    _write(df, p, factor_name, code)


def _read_wide(p: Path) -> Optional[pd.DataFrame]:
    if not p.exists():
        return None
    df = pd.read_parquet(p, engine="pyarrow")
    if df.empty:
        return None
    return df


def load(factor_name: str,
         code: Optional[str] = None,
         start: Optional[str] = None,
         end: Optional[str] = None,
         codes: Optional[list] = None) -> Optional[pd.DataFrame]:
    p = _path(factor_name, code)
    if not p.exists():
        return None
    df = pd.read_parquet(p, engine="pyarrow")
    if df.empty:
        return None
    if start:
        df = df[df.index >= pd.Timestamp(start)]
    if end:
        df = df[df.index <= pd.Timestamp(end)]
    if code is None and codes is not None:
        cols = [c for c in (str(x) for x in codes) if c in df.columns]
        if not cols:
            return None
        df = df[cols]
    return df if not df.empty else None


def exists(factor_name: str, code: Optional[str] = None) -> bool:
    return _path(factor_name, code).exists()


def last_date(factor_name: str, code: Optional[str] = None) -> Optional[str]:
    df = load(factor_name, code=code)
    if df is None or df.empty:
        return None
    return df.index.max().strftime("%Y-%m-%d")


def coverage(factor_name: str) -> pd.Series:
    """宽表各列的非 NaN 行数（因子覆盖率检查）。非宽表返回空 Series。"""
    df = load(factor_name)
    if df is None:
        return pd.Series(dtype="int64")
    return df.notna().sum()
