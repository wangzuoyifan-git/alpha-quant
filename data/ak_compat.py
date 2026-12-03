"""AKShare 接口名兼容层（集中收口上游改名，避免全项目散落硬编码）。

背景
----
AKShare 在 1.20.44~1.20.46 对港股/宏观等接口做了批量改名（如
``stock_hk_daily`` -> ``stock_hk_hist_sina``）。本项目 requirements.txt 原先
写的是 ``akshare>=1.12.0``（无上界），环境升到 1.20.65 后，业务代码里的旧名
全部抛 AttributeError；而多数调用点被 ``try/except`` 吞掉，只打 warning，
导致数据静默停更十余天才被发现。

设计
----
1. 一处别名表 + 双向解析：新版用新名、老版（如 WSL 侧旧 akshare）用旧名，
   两边都能跑，不再为某个环境硬编码。
2. 模块导入时自动 ``install()``（由 ``data/__init__.py`` 触发），把缺失的旧名
   挂到 akshare 模块上，业务代码零改动即可恢复。
3. 自检 CLI ``python -m data.ak_compat --check``：扫描全项目 ``ak.*`` 调用，
   任何无法解析的接口都显式报出并以非零码退出。已接入 scripts/update_daily.sh
   的启动预检，保证上游再次改名时当天暴露，而不是静默失效。

⚠️ 新增/变更 AKShare 接口时，只需维护 ALIASES 一张表，然后跑一次自检。

⚠️ 别名映射要求两边「调用签名 + 返回列名」兼容。已逐一实测（2026-12-03，
akshare 1.20.65）；其中 stock_hk_daily -> stock_hk_hist_sina 另做过 1692 个
重叠交易日六列逐日零偏差验证。
"""

from __future__ import annotations

import argparse
import importlib
import re
import sys
from pathlib import Path

# 旧名 -> 新名。左边是本项目历史代码里用的名字，右边是当前 AKShare 的名字。
ALIASES: dict[str, str] = {
    # 港股 K 线 / 指数（1.20.44 / 1.20.46 改名）
    "stock_hk_daily": "stock_hk_hist_sina",
    "stock_hk_index_daily_sina": "index_hk_daily_sina",
    # 申万行业（1.20.45 改名；meta 域）
    "sw_index_first_info": "index_first_info_sw",
    # 宏观域
    "bond_zh_us_rate": "bond_zh_us_yield_em",
    "macro_china_cpi_monthly": "macro_china_cpi",
    "macro_china_ppi_yearly": "macro_china_ppi",
    "macro_china_money_supply": "macro_china_money_supply_em",
    "macro_china_shrzgm": "macro_china_social_financing",
    "currency_boc_safe": "fx_central_parity_safe",
    "futures_foreign_hist": "futures_foreign_hist_sina",
    "index_us_stock_sina": "index_us_daily_sina",
    "stock_market_fund_flow": "stock_fund_flow_market_em",
    # A 股日线（fetcher 备源）
    "stock_zh_a_hist": "stock_zh_a_hist_em",
}

# 反向表：业务代码若已改用新名，在旧版 akshare 上回退到旧名
_REVERSE: dict[str, str] = {new: old for old, new in ALIASES.items()}

# install() 注入过的别名：{被注入的名字: 实际指向的接口名}。
# 单独记录，才能在自检里如实显示「哪些接口是靠兼容层救回来的」，
# 而不是因为注入后旧名存在就误报为原生可用。
_INJECTED: dict[str, str] = {}


def _ak_module():
    return importlib.import_module("akshare")


def resolve(name: str):
    """返回 (可调用接口, 实际解析到的名字)。找不到抛 AttributeError。

    解析顺序：注入记录 -> 原名 -> 正向别名（旧名找新名）-> 反向别名（新名找旧名）。
    """
    ak = _ak_module()
    injected = _INJECTED.get(name)
    if injected:
        fn = getattr(ak, injected, None)
        if callable(fn):
            return fn, injected

    fn = getattr(ak, name, None)
    if callable(fn):
        return fn, name

    for candidate in (ALIASES.get(name), _REVERSE.get(name)):
        if candidate is None:
            continue
        fn = getattr(ak, candidate, None)
        if callable(fn):
            return fn, candidate

    raise AttributeError(
        f"AKShare 接口 {name!r} 在当前版本中不存在，且无可用别名。"
        f"请更新 data/ak_compat.py 的 ALIASES（akshare {getattr(ak, '__version__', '?')}）"
    )


def install() -> dict[str, str]:
    """把缺失的旧名注册为 akshare 模块属性，让历史调用点无需改动即可工作。

    返回 {旧名: 实际接口名}。akshare 未安装时静默返回空 dict（不阻断其他数据域）。
    """
    try:
        ak = _ak_module()
    except ImportError:
        return {}

    patched: dict[str, str] = {}
    for old, new in {**ALIASES, **_REVERSE}.items():
        # 已由本模块注入过的直接沿用，避免重复注入时把别名指向别名
        if old in _INJECTED:
            patched[old] = _INJECTED[old]
            continue
        if getattr(ak, old, None) is not None:
            continue
        target = getattr(ak, new, None)
        if callable(target):
            setattr(ak, old, target)
            _INJECTED[old] = new
            patched[old] = new
    return patched


def used_interface_names(root: Path | None = None) -> dict[str, list[str]]:
    """扫描项目源码里所有 ``ak.<name>`` 调用，返回 {接口名: [文件:行号]}。"""
    root = root or Path(__file__).resolve().parent.parent
    pattern = re.compile(r"\bak\.([A-Za-z_][A-Za-z0-9_]*)")
    found: dict[str, list[str]] = {}
    skip_parts = {".venv", "__pycache__", ".git", "tests", "reference", "node_modules"}
    for path in root.rglob("*.py"):
        if skip_parts.intersection(path.parts):
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for match in pattern.finditer(text):
            line = text.count("\n", 0, match.start()) + 1
            found.setdefault(match.group(1), []).append(
                f"{path.relative_to(root).as_posix()}:{line}"
            )
    return found


def check(root: Path | None = None) -> tuple[list[tuple[str, str]], list[str]]:
    """自检：返回 ([(接口名, 实际解析名)], [失效接口名])。"""
    ok: list[tuple[str, str]] = []
    missing: list[str] = []
    for name in sorted(used_interface_names(root)):
        try:
            _, actual = resolve(name)
        except AttributeError:
            missing.append(name)
        else:
            ok.append((name, actual))
    return ok, missing


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AKShare 接口兼容层自检")
    parser.add_argument("--check", action="store_true", help="扫描并校验项目所有 ak.* 调用")
    parser.add_argument("--root", type=Path, default=None, help="项目根目录")
    args = parser.parse_args(argv)

    ak = _ak_module()
    patched = install()
    print(f"AKShare 版本: {getattr(ak, '__version__', '?')}")
    print(f"别名表: {len(ALIASES)} 组，本次注入兼容别名 {len(patched)} 个")
    for old, new in sorted(patched.items()):
        print(f"  + ak.{old} -> ak.{new}")
    if not patched:
        print("  （当前版本接口名全部原生可用，无需兼容注入）")

    if not args.check:
        return 0

    ok, missing = check(args.root)
    remapped = [(n, a) for n, a in ok if n != a]
    print(f"\n项目接口自检: 共 {len(ok) + len(missing)} 个，可用 {len(ok)}，失效 {len(missing)}")
    for name, actual in remapped:
        print(f"  [兼容] ak.{name} -> ak.{actual}")
    if missing:
        print("\n[FAIL] 以下接口在当前 AKShare 版本下无法解析：")
        for name in missing:
            locs = used_interface_names(args.root).get(name, [])
            print(f"  ak.{name}  <- {', '.join(locs[:4])}")
        print("请更新 data/ak_compat.py 的 ALIASES 后重试。")
        return 1
    print("[OK] 全部接口可解析")
    return 0


if __name__ == "__main__":
    sys.exit(main())
