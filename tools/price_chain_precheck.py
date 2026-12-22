"""每日价格链预检（只告警、不修改任何数据、不改退出码）。

检查内容（规则见 docs/data.md 2.1）：
  1. 复权断链：|(close/prev_close-1)*100 - pct_chg| > 0.5pp（A 股个股/ETF、港股）
  2. A 股个股单日涨跌幅超过板块上限（price_limit_pct + 0.5pp 容差）
  3. 复权因子列缺失（A 股个股/ETF/港股）

用法：
    python -m tools.price_chain_precheck [--root data/market] [--workers 8]

该命令接入 scripts/update_daily.sh 收尾校验之后：只输出告警与修复建议，
不删除、不修改任何文件，始终返回 0（不判失败）。
"""
from __future__ import annotations

import argparse
import logging
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd

from data.quality import check_price_anomaly, find_broken_chain

ROOT = Path(__file__).parent.parent
MARKET_DIR = ROOT / "data" / "market"

_TARGETS = (
    ("cn/stock", "cn_stock", "A 股个股"),
    ("cn/etf", "cn_etf", "A 股 ETF"),
    ("hk/stock", "hk_stock", "港股个股"),
)
_NEED_ADJ = {"cn_stock", "cn_etf", "hk_stock"}


def _scan_one(p: Path, code_type: str):
    code = p.stem
    try:
        df = pd.read_parquet(p)
    except Exception as e:
        return {"code": code, "error": str(e)}
    broken = find_broken_chain(df)
    anomalies = []
    if code_type == "cn_stock":
        anomalies = check_price_anomaly(df, code)
    missing_adj = False
    if code_type in _NEED_ADJ:
        missing_adj = ("adj_factor" not in df.columns
                       or df["adj_factor"].isna().all())
    return {
        "code": code,
        "broken": broken,
        "anomalies": anomalies,
        "missing_adj": missing_adj,
    }


def scan_dir(directory: Path, code_type: str = "cn_stock",
             workers: int = 8) -> dict:
    """只读扫描目录下全部 parquet，返回统计与样例（不写任何文件）。"""
    directory = Path(directory)
    files = sorted(directory.glob("*.parquet")) if directory.exists() else []
    results = []
    if files:
        with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
            results = list(ex.map(lambda p: _scan_one(p, code_type), files))

    broken_rows = 0
    broken_codes = []
    broken_samples = []
    limit_anomalies = []
    missing_adj = 0
    errors = []
    for r in results:
        if r.get("error"):
            errors.append((r["code"], r["error"]))
            continue
        broken = r.get("broken")
        if broken is not None and len(broken):
            broken_rows += len(broken)
            broken_codes.append(r["code"])
            if len(broken_samples) < 10:
                for dt, row in broken.head(3).iterrows():
                    broken_samples.append({
                        "code": r["code"], "date": str(dt)[:10],
                        "calc_ret": round(float(row["calc_ret"]), 3),
                        "pct_chg": round(float(row["pct_chg"]), 3),
                    })
        if r.get("anomalies"):
            limit_anomalies.extend(r["anomalies"])
        if r.get("missing_adj"):
            missing_adj += 1
    return {
        "dir": str(directory),
        "code_type": code_type,
        "files": len(files),
        "broken_rows": int(broken_rows),
        "broken_codes": sorted(broken_codes),
        "broken_samples": broken_samples,
        "limit_anomalies": limit_anomalies,
        "missing_adj_files": int(missing_adj),
        "errors": errors,
    }


def run_precheck(market_dir: Path = MARKET_DIR, workers: int = 8) -> dict:
    out = {}
    for rel, ctype, _label in _TARGETS:
        res = scan_dir(Path(market_dir) / rel, code_type=ctype, workers=workers)
        out[rel] = res
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="价格链预检（只告警，不修改数据）")
    ap.add_argument("--root", default=str(MARKET_DIR), help="market 目录（默认 data/market）")
    ap.add_argument("--workers", type=int, default=8)
    args = ap.parse_args(argv)
    print("[价格链预检] 只告警、不修改任何数据、退出码恒为 0")
    try:
        summary = run_precheck(Path(args.root), workers=args.workers)
    except Exception as e:
        print(f"  [警告] 预检执行异常（不影响本次更新结果）: {e}")
        return 0

    hints = []
    for rel, _ctype, label in _TARGETS:
        r = summary[rel]
        issues = []
        if r["broken_rows"]:
            issues.append(f"复权断链 {r['broken_rows']} 行 / {len(r['broken_codes'])} 只")
        if r["limit_anomalies"]:
            codes = sorted({a["code"] for a in r["limit_anomalies"]})
            issues.append(f"涨跌幅超限 {len(r['limit_anomalies'])} 条 / {len(codes)} 只")
        if r["missing_adj_files"]:
            issues.append(f"缺复权因子 {r['missing_adj_files']} 只")
        status = "[警告]" if issues else "[OK]"
        print(f"  {status} {label}（{rel}）: 文件 {r['files']} 只"
              + ("；" + "；".join(issues) if issues else "；无异常"))
        if r["broken_rows"]:
            sample = ", ".join(f"{s['code']}@{s['date']}" for s in r["broken_samples"][:5])
            print(f"      断链示例: {sample}")
            if rel == "cn/stock":
                hints.append("A 股个股: python main.py repair-chain")
            elif rel == "cn/etf":
                hints.append("A 股 ETF: python main.py repair-etf-adj（或 --from-qfq 迁移）")
            else:
                hints.append("港股个股: python main.py repair-hk-adj")
        if r["limit_anomalies"]:
            sample = ", ".join(
                f"{a['code']}@{a['date']}({a['pct_chg']:+.2f}%>{a['limit']:.0f}%)"
                for a in r["limit_anomalies"][:5])
            print(f"      涨跌幅示例: {sample}（新股/复牌首日等无涨跌幅限制情形需人工确认，不自动删）")
        if r["missing_adj_files"]:
            hints.append("A 股完整因子: python main.py backfill-adj-factor；"
                         "ETF/港股: python main.py repair-etf-adj / repair-hk-adj")
        if r["errors"]:
            print(f"      [警告] 读取失败 {len(r['errors'])} 个: "
                  f"{', '.join(c for c, _ in r['errors'][:5])}")
    if hints:
        print("  修复建议（确认后再手动执行，预检不自动修复）:")
        for h in dict.fromkeys(hints):
            print(f"    - {h}")
    print("[价格链预检] 完成（仅告警）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
