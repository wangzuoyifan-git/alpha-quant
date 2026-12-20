"""
代码映射公共工具（docs/data.md 2.9）

项目内部主键是 6 位纯数字；对外数据接口需要带交易所后缀的 ts_code。
新增代码一律引用本模块，禁止再手写 startswith 规则。

规则：
  stock : 6→SH；4/8/92→BJ；其余 9→SH（沪市 B 股）；其余→SZ
  fund  : 15/16/18→SZ；其余→SH
  index : 0/8/9 开头→SH；其余→SZ（沿用既有规则；中证系列 .CSI 后缀尚未区分）
  hk    : 5 位数字补齐→HK
已带后缀的输入原样返回（后缀转大写），保证幂等。
"""
from __future__ import annotations

_SUFFIXES = (".SH", ".SZ", ".BJ", ".HK", ".CSI")


def _split(code) -> tuple[str, str | None]:
    s = str(code).strip().upper()
    for suf in _SUFFIXES:
        if s.endswith(suf):
            return s[: -len(suf)], suf
    return s, None


def norm_code6(code) -> str:
    """去掉交易所后缀与空白，返回纯代码。"""
    return _split(code)[0]


def _with(base: str, suffix: str) -> str:
    return f"{base}.{suffix}"


def stock_ts_code(code) -> str:
    """A 股代码 → Tushare ts_code。"""
    base, suf = _split(code)
    if suf:
        return _with(base, suf.lstrip("."))
    if base.startswith("6"):
        return f"{base}.SH"
    if base.startswith(("4", "8")) or base.startswith("92"):
        return f"{base}.BJ"
    if base.startswith("9"):
        return f"{base}.SH"   # 900xxx 沪市 B 股
    return f"{base}.SZ"


def fund_ts_code(code) -> str:
    """场内基金代码 → Tushare ts_code。"""
    base, suf = _split(code)
    if suf:
        return _with(base, suf.lstrip("."))
    return f"{base}.SZ" if base.startswith(("15", "16", "18")) else f"{base}.SH"


def index_ts_code(code) -> str:
    """指数代码 → Tushare ts_code（沿用既有规则）。"""
    base, suf = _split(code)
    if suf:
        return _with(base, suf.lstrip("."))
    return f"{base}.SH" if base[:1] in ("0", "8", "9") else f"{base}.SZ"


def hk_ts_code(code) -> str:
    """港股代码 → Tushare ts_code（5 位数字补齐）。"""
    base, suf = _split(code)
    if suf:
        return _with(base, suf.lstrip("."))
    return f"{base.zfill(5)}.HK"


_KINDS = {
    "stock": stock_ts_code,
    "fund": fund_ts_code,
    "index": index_ts_code,
    "hk": hk_ts_code,
}


def to_ts_code(code, kind: str = "stock") -> str:
    """按标的类型映射为 ts_code。"""
    fn = _KINDS.get(kind)
    if fn is None:
        raise ValueError(f"未知标的类型 kind={kind!r}，可选 {sorted(_KINDS)}")
    return fn(code)
