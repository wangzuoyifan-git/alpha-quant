"""
复权口径与执行层原始价换算（规则见 docs/data.md 2.1）。

底层研究库统一后复权（hfq），历史价不随新的分红/折算变动：
  - A 股个股 / ETF：hfq = raw × adj_factor
  - 港股个股：      hfq = raw × adj_factor + adj_cash（新浪加法复权）
  - 指数：          不复权

执行层（信号输出、推送、指令单、持仓展示）只读原始价：
  - A 股 / ETF：raw = close / adj_factor
  - 港股：      raw = (close − adj_cash) / adj_factor
  - 缺少复权因子时按原值（比例 1.0）处理，不抛错。

对外接口：
  raw_scale(code, date=None, asset_type="stock", market="cn") -> float  # raw_close / hfq_close
  to_raw_price(code, price, date=None, asset_type="stock", market="cn") -> float
  scale_exit_levels(exit_levels, scale) -> ExitLevels | dict
  convert_signals_to_raw(signals, date=None, asset_types=None, market="cn") -> list[Signal]
"""
from __future__ import annotations

import logging
import math
from typing import Iterable, List, Optional

logger = logging.getLogger(__name__)


def raw_scale_from_row(row, market: str = "cn", asset_type: str = "stock") -> float:
    """由单行行情（含 close / adj_factor / adj_cash）计算 raw_close / hfq_close。"""
    if row is None:
        return 1.0
    try:
        close = float(row.get("close"))
        factor = float(row.get("adj_factor"))
    except (TypeError, ValueError, AttributeError):
        return 1.0
    if not (math.isfinite(close) and math.isfinite(factor)) or close <= 0 or factor <= 0:
        return 1.0
    if market == "hk" and asset_type == "stock":
        try:
            cash = float(row.get("adj_cash") or 0.0)
        except (TypeError, ValueError):
            cash = 0.0
        if not math.isfinite(cash):
            cash = 0.0
        raw_close = (close - cash) / factor
    else:
        raw_close = close / factor
    if not math.isfinite(raw_close) or raw_close <= 0:
        return 1.0
    return raw_close / close


def raw_scale(code: str, date: Optional[str] = None,
              asset_type: str = "stock", market: str = "cn") -> float:
    """取指定日期（或之前最近一行）的原始价换算比例 raw_close / hfq_close。

    指数不复权、文件不存在或缺复权因子时返回 1.0。
    """
    if asset_type == "index":
        return 1.0
    try:
        import data.store as store
        df = store.load(code, asset_type=asset_type, market=market, end=date)
    except Exception as e:
        logger.debug(f"raw_scale {market}/{asset_type}/{code} 读取失败: {e}")
        return 1.0
    if df is None or df.empty:
        return 1.0
    return raw_scale_from_row(df.iloc[-1], market=market, asset_type=asset_type)


def to_raw_price(code: str, price: float, date: Optional[str] = None,
                 asset_type: str = "stock", market: str = "cn") -> float:
    """后复权价 → 原始价（现价）。"""
    try:
        p = float(price)
    except (TypeError, ValueError):
        return price
    if not math.isfinite(p):
        return price
    return p * raw_scale(code, date=date, asset_type=asset_type, market=market)


def _scale_dict_price(d: dict, key: str, scale: float) -> None:
    v = d.get(key)
    if isinstance(v, (int, float)) and v and math.isfinite(float(v)):
        d[key] = float(v) * scale


def scale_exit_levels(exit_levels, scale: float):
    """按同一比例缩放出场价位（ExitLevels 对象或已序列化 dict），返回新对象。"""
    if exit_levels is None or scale == 1.0:
        return exit_levels
    if isinstance(exit_levels, dict):
        out = dict(exit_levels)
        for k in ("stop_loss", "take_profit", "atr", "support", "resistance"):
            _scale_dict_price(out, k, scale)
        if isinstance(out.get("scale_levels"), list):
            levels = []
            for lv in out["scale_levels"]:
                if isinstance(lv, dict):
                    lv2 = dict(lv)
                    _scale_dict_price(lv2, "price", scale)
                    levels.append(lv2)
                else:
                    levels.append(lv)
            out["scale_levels"] = levels
        return out
    # dataclass ExitLevels
    try:
        from dataclasses import replace
        levels = [
            replace(lv, price=float(lv.price) * scale) if getattr(lv, "price", 0) else lv
            for lv in (exit_levels.scale_levels or [])
        ]
        return replace(
            exit_levels,
            stop_loss=round(float(exit_levels.stop_loss) * scale, 4) if exit_levels.stop_loss else exit_levels.stop_loss,
            take_profit=round(float(exit_levels.take_profit) * scale, 4) if exit_levels.take_profit else exit_levels.take_profit,
            atr=round(float(exit_levels.atr) * scale, 4) if exit_levels.atr else exit_levels.atr,
            support=round(float(exit_levels.support) * scale, 4) if exit_levels.support else exit_levels.support,
            resistance=round(float(exit_levels.resistance) * scale, 4) if exit_levels.resistance else exit_levels.resistance,
            scale_levels=levels,
        )
    except Exception as e:
        logger.debug(f"scale_exit_levels 失败: {e}")
        return exit_levels


def _resolve_asset_type(code: str, asset_types: Optional[Iterable[str]],
                        market: str = "cn") -> str:
    types: List[str] = [t for t in (asset_types or []) if t]
    if len(types) == 1:
        return types[0]
    try:
        import data.store as store
        for t in (types or ["stock", "etf", "index"]):
            if store.exists(code, asset_type=t, market=market):
                return t
    except Exception:
        pass
    return types[0] if types else "stock"


def convert_signals_to_raw(signals: list, date: Optional[str] = None,
                           asset_types: Optional[Iterable[str]] = None,
                           market: str = "cn") -> list:
    """把信号及其附带价位统一从后复权换算为原始价（原地修改并返回）。

    转换范围：Signal.price、extra.exit_levels、extra.key_levels、
    extra.analysis 的 price_low_20d / price_high_20d。其余非价格字段不动。
    """
    cache: dict = {}
    for s in signals:
        code = getattr(s, "code", None)
        if not code:
            continue
        extra = getattr(s, "extra", None) or {}
        asset_type = extra.get("asset_type") or _resolve_asset_type(
            code, asset_types, market=market)
        if asset_type == "index":
            continue
        key = (code, asset_type, market)
        if key not in cache:
            cache[key] = raw_scale(code, date=date, asset_type=asset_type, market=market)
        scale = cache[key]
        if scale == 1.0:
            continue
        try:
            s.price = float(s.price) * scale
        except (TypeError, ValueError):
            pass
        if isinstance(extra, dict):
            if "exit_levels" in extra and extra["exit_levels"] is not None:
                extra["exit_levels"] = scale_exit_levels(extra["exit_levels"], scale)
            kl = extra.get("key_levels")
            if isinstance(kl, list):
                for item in kl:
                    if isinstance(item, dict):
                        _scale_dict_price(item, "price", scale)
            analysis = extra.get("analysis")
            if isinstance(analysis, dict):
                _scale_dict_price(analysis, "price_low_20d", scale)
                _scale_dict_price(analysis, "price_high_20d", scale)
    return signals
