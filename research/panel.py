"""研究用行情面板：把全市场日线一次性读成 日期 x 代码 的 numpy 矩阵。

只用于离线回测研究，不参与生产扫描。内存约 200MB，首次构建后缓存到
data/cache/research_panel_{asset}_{start}_{end}.npz，后续秒级加载。

契约见 research/README.md「面板契约」：
- end=None 表示「本地数据的最新交易日」，数据推进后缓存自动重建
- fields 可配置；缓存缺少所请求字段时自动重建
- 缓存 meta 记录复权口径标记（PRICE_BASIS）；口径变更（递增版本号）或旧缓存无标记时自动失效重建
- 缓存文件不依赖 allow_pickle
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from data.store import BASE_DIR, load_ipo_dates

CACHE_DIR = Path(__file__).parent.parent / "data" / "cache"
CACHE_DIR.mkdir(parents=True, exist_ok=True)

# 原有 10 个字段（已发布研究结论的口径）+ 换手率/估值补充字段
FIELDS = ("open", "high", "low", "close", "volume", "amount",
          "is_st", "pe_ttm", "pb_mrq", "pct_chg")
DEFAULT_FIELDS = FIELDS + ("turn", "ps_ttm", "pcf_ttm")

_SCHEMA = 3   # 缓存结构版本；旧缓存（无 meta、object 数组、turn 填 0）会被自动重建
# 复权口径标记（docs/data.md「复权口径统一」）：写入缓存 meta，执行期比对；口径变更时递增版本号，
# 所有旧缓存自动失效重建（2026-12-22 新增，防止口径已迁移而缓存仍给旧价）
PRICE_BASIS = "hfq:v1"


@dataclass
class Panel:
    dates: pd.DatetimeIndex
    codes: list[str]
    data: dict[str, pd.DataFrame]   # field -> DataFrame(dates x codes)

    def __getitem__(self, field: str) -> pd.DataFrame:
        return self.data[field]

    def slice(self, start: str | None = None, end: str | None = None) -> Panel:
        mask = np.ones(len(self.dates), dtype=bool)
        if start:
            mask &= self.dates >= pd.Timestamp(start)
        if end:
            mask &= self.dates <= pd.Timestamp(end)
        return Panel(
            dates=self.dates[mask],
            codes=self.codes,
            data={k: v.loc[mask] for k, v in self.data.items()},
        )


def latest_trading_date(asset_type: str = "stock") -> str | None:
    """本地数据的最新交易日（YYYY-MM-DD）。

    优先读交易日历（不超过今天）；日历缺失时回退到抽样读取行情文件的最后日期。
    """
    today = pd.Timestamp.today().normalize()
    cal = BASE_DIR / "meta" / "calendar.parquet"
    if cal.exists():
        try:
            c = pd.read_parquet(cal)
            if "is_trading" in c.columns:
                c = c[c["is_trading"] == 1]
            s = pd.DatetimeIndex(c.index)
            s = s[s <= today]
            if len(s):
                return s.max().strftime("%Y-%m-%d")
        except Exception:
            pass
    src = BASE_DIR / "cn" / asset_type
    files = sorted(src.glob("*.parquet"))[:50]
    last = None
    for p in files:
        try:
            idx = pd.read_parquet(p, columns=[]).index
        except Exception:
            continue
        if len(idx) and (last is None or idx.max() > last):
            last = idx.max()
    return last.strftime("%Y-%m-%d") if last is not None else None


def _cache_path(asset_type: str, start: str, end: str) -> Path:
    return CACHE_DIR / f"research_panel_{asset_type}_{start}_{end}.npz"


def _auto_marker(asset_type: str, start: str) -> Path:
    return CACHE_DIR / f"research_panel_{asset_type}_{start}.auto.txt"


def _read_cache(cache: Path, fields: tuple) -> Panel | None:
    if not cache.exists():
        return None
    try:
        z = np.load(cache, allow_pickle=False)
        meta = json.loads(str(z["meta"]))
        if (meta.get("schema") != _SCHEMA or meta.get("adj") != PRICE_BASIS
                or not set(fields) <= set(meta["fields"])):
            return None
        dates = pd.DatetimeIndex(z["dates"])
        codes = [str(c) for c in z["codes"]]
        data = {f: pd.DataFrame(z[f], index=dates, columns=codes) for f in fields}
        return Panel(dates=dates, codes=codes, data=data)
    except Exception:
        # 旧缓存（object 数组 / 无 meta）无法在 allow_pickle=False 下读取 → 视为失效
        return None


def _write_cache(cache: Path, panel: Panel, fields: tuple, auto: bool,
                asset_type: str, start: str) -> None:
    arrs = {f: panel.data[f].to_numpy(dtype="float32") for f in fields}
    np.savez_compressed(
        cache,
        dates=np.array(panel.dates, dtype="datetime64[ns]"),
        codes=np.array(panel.codes, dtype="<U16"),
        meta=np.array(json.dumps({"schema": _SCHEMA, "adj": PRICE_BASIS, "fields": list(fields),
                                  "end": panel.dates[-1].strftime("%Y-%m-%d")})),
        **arrs,
    )
    if auto:
        marker = _auto_marker(asset_type, start)
        try:
            prev = marker.read_text(encoding="utf-8").strip()
            old = cache.parent / prev
            if prev and old != cache and old.exists():
                old.unlink()   # 替换旧自动缓存，避免每个交易日累积一份 200MB
        except OSError:
            pass
        marker.write_text(cache.name, encoding="utf-8")


def load_panel(start: str = "2024-01-02", end: str | None = None,
               asset_type: str = "stock", fields: tuple | list | None = None,
               use_cache: bool = True) -> Panel:
    fields = tuple(fields) if fields else DEFAULT_FIELDS
    if "close" not in fields:
        raise ValueError("fields 必须包含 close（面板以 close 的日期 x 代码为基准对齐）")
    auto = end is None
    if auto:
        end = latest_trading_date(asset_type)
        if end is None:
            raise FileNotFoundError(f"本地无 {asset_type} 行情: {BASE_DIR / 'cn' / asset_type}")

    cache = _cache_path(asset_type, start, end)
    if use_cache:
        hit = _read_cache(cache, fields)
        if hit is not None:
            return hit

    src = BASE_DIR / "cn" / asset_type
    files = sorted(src.glob("*.parquet"))
    if not files:
        raise FileNotFoundError(f"本地无 {asset_type} 行情: {src}")

    frames: dict[str, dict] = {f: {} for f in fields}
    for i, p in enumerate(files):
        code = p.stem
        if asset_type == "stock" and code[0] in ("4", "8"):
            continue  # 北交所
        try:
            df = pd.read_parquet(p)
        except Exception:
            continue
        df = df[(df.index >= pd.Timestamp(start)) & (df.index <= pd.Timestamp(end))]
        if df.empty:
            continue
        for f in fields:
            if f in df.columns:
                frames[f][code] = df[f]
        if (i + 1) % 1000 == 0:
            print(f"  读取 {asset_type} {i+1}/{len(files)}", flush=True)

    if not frames["close"]:
        raise ValueError("面板为空")
    codes0 = list(pd.DataFrame(frames["close"]).columns)
    dates0 = pd.DataFrame(frames["close"]).sort_index().index
    data = {}
    for f in fields:
        if frames[f]:
            data[f] = pd.DataFrame(frames[f]).sort_index().astype("float32")
        else:
            data[f] = pd.DataFrame(index=dates0, columns=codes0, dtype="float32")
    # 对齐到共同日期
    dates = data["close"].index
    for f in fields:
        data[f] = data[f].reindex(index=dates)
    codes = list(data["close"].columns)
    # 停牌/缺失日：close 向前填充用于计算指标，但成交量置 0
    for f in ("close", "high", "low"):
        if f in data:
            data[f] = data[f].ffill()
    for f in ("amount", "volume"):
        if f in data:
            data[f] = data[f].fillna(0)
    # turn 不填充：缺失可能是「正常交易但字段缺失」，填 0 会制造假因子值（见 README 面板契约 5）
    if "is_st" in data:
        data["is_st"] = data["is_st"].fillna(0 if asset_type == "etf" else 1)

    panel = Panel(dates=pd.DatetimeIndex(dates), codes=codes, data=data)
    if use_cache:
        _write_cache(cache, panel, fields, auto, asset_type, start)
    return panel


def listing_age(panel: Panel) -> pd.DataFrame:
    """每个交易日各股票已上市天数（自然日），缺失按数据首日估算。"""
    ipo = load_ipo_dates()
    first_valid = panel["close"].apply(
        lambda s: s.first_valid_index() if s.first_valid_index() is not None else pd.NaT
    )
    ages = pd.DataFrame(index=panel.dates, columns=panel.codes, dtype="float32")
    for c in panel.codes:
        entry = ipo.get(f"cn:{c}", {})
        d0 = entry.get("ipo_date")
        start = pd.Timestamp(d0) if d0 else first_valid[c]
        if pd.isna(start):
            ages[c] = 0
        else:
            ages[c] = (panel.dates - start).days
    return ages


def eligibility(panel: Panel, min_amount: float = 30_000_000,
                min_age_days: int = 60, exclude_st: bool = True) -> pd.DataFrame:
    """信号/买入日的可交易过滤。只使用当日及之前信息。"""
    close = panel["close"]
    amount = panel["amount"]
    valid = close.notna() & panel["open"].notna()
    age = listing_age(panel)
    ok = valid & (amount >= min_amount) & (age >= min_age_days)
    if exclude_st:
        ok &= panel["is_st"].fillna(1) == 0
    return ok


def save_meta(extra: dict) -> None:
    p = CACHE_DIR / "research_meta.json"
    existing = {}
    if p.exists():
        existing = json.loads(p.read_text(encoding="utf-8"))
    existing.update(extra)
    p.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")
