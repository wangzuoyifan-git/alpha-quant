"""清理 A 股 K 线中的停牌残留行，并输出复权断链清单（规则见 docs/data.md 2.1）。

用法：
    python -m tools.clean_price_chain            # 预检（只读，不改任何文件）
    python -m tools.clean_price_chain --apply    # 导出 → 备份 → 删除 → 复检

--apply 时在输出目录写：
    suspension_rows.csv     被删除的原始行（含 code 列）
    backup/<code>.parquet   改动前的原文件（仅受影响文件）
    summary.json            本次统计
"""
from __future__ import annotations

import argparse
import json
import shutil
from datetime import datetime
from pathlib import Path

import pandas as pd

from data.quality import drop_suspension_rows, find_broken_chain, find_suspension_rows

ROOT = Path(__file__).parent.parent
STOCK_DIR = ROOT / "data" / "market" / "cn" / "stock"


def clean_dir(stock_dir: Path, out_dir: Path, apply: bool = False) -> dict:
    """扫描 stock_dir 下全部个股 parquet。

    apply=False 只统计、不写文件；apply=True 时把 trade_status="0" 的行汇总导出，
    受影响文件先备份再原子写回清理后的数据。
    返回 {"residue_rows","affected_files","broken_rows","broken_stocks",
          "broken_codes","applied"}。
    """
    stock_dir = Path(stock_dir)
    out_dir = Path(out_dir)
    removed_frames: list[pd.DataFrame] = []
    broken_codes: list[str] = []
    broken_rows = 0
    affected = 0
    backup_dir = out_dir / "backup"
    for p in sorted(stock_dir.glob("*.parquet")):
        code = p.stem
        df = pd.read_parquet(p)
        rem = find_suspension_rows(df)
        if len(rem):
            affected += 1
            tagged = rem.copy()
            tagged.insert(0, "code", code)
            removed_frames.append(tagged)
            if apply:
                backup_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(p, backup_dir / p.name)
                cleaned, _ = drop_suspension_rows(df)
                tmp = p.with_name(p.name + ".tmp")
                cleaned.to_parquet(tmp, engine="pyarrow", compression="snappy")
                tmp.replace(p)
                df = cleaned
        n = len(find_broken_chain(df))
        if n:
            broken_rows += n
            broken_codes.append(code)

    summary = {
        "residue_rows": int(sum(len(f) for f in removed_frames)),
        "affected_files": affected,
        "broken_rows": int(broken_rows),
        "broken_stocks": len(broken_codes),
        "broken_codes": broken_codes,
        "applied": bool(apply),
    }
    if apply:
        out_dir.mkdir(parents=True, exist_ok=True)
        if removed_frames:
            all_removed = pd.concat(removed_frames)
            all_removed.to_csv(out_dir / "suspension_rows.csv",
                               index_label="date", encoding="utf-8-sig")
        else:
            pd.DataFrame(columns=["code", "date"]).to_csv(
                out_dir / "suspension_rows.csv", index=False, encoding="utf-8-sig")
        (out_dir / "summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="清理 A 股 K 线停牌残留行并输出复权断链清单")
    ap.add_argument("--apply", action="store_true", help="执行清理（默认只读预检）")
    ap.add_argument("--stock-dir", default=str(STOCK_DIR))
    ap.add_argument("--out-dir", default=None)
    args = ap.parse_args(argv)
    out = (Path(args.out_dir) if args.out_dir
           else ROOT / "data" / "processed" / f"price_cleanup_{datetime.now():%Y%m%d}")
    res = clean_dir(args.stock_dir, out, apply=args.apply)
    print(f"[停牌残留清理] {'已执行' if args.apply else '预检（未改动任何文件）'}")
    print(f"  残留行: {res['residue_rows']}  涉及文件: {res['affected_files']}")
    print(f"  复权断链: {res['broken_rows']} 行 / {res['broken_stocks']} 只")
    if res["broken_codes"]:
        head = " ".join(res["broken_codes"][:30])
        more = " ..." if len(res["broken_codes"]) > 30 else ""
        print(f"  断链股票: {head}{more}")
        print("  修复: python main.py repair-chain")
    if args.apply:
        print(f"  导出与备份: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
