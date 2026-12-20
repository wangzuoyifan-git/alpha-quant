"""因子评估报告：对已落盘的 factor 域因子运行 research/factor_eval.py，输出 IC / 分组汇总。

用法：
    python -m research.factor_report                 # 评估全部已落盘因子，打印表格并写出 data/cache/factor_report.md
    python -m research.factor_report --horizon 5   # 换未来收益窗口（窗口敏感性）

另提供 pit_check()：从原始单标的 K 线独立重算，逐格核对落盘值，验证不使用未来数据。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

import data.store_factor as store_factor
from data.factor_spec import FACTOR_SPECS, REQUIRED_FIELDS
from research import factor_eval as fe
from research.panel import load_panel

REPORT_PATH = Path(__file__).parent.parent / "data" / "cache" / "factor_report.md"


def _eligible_mask(panel, min_amount: float = 30_000_000) -> pd.DataFrame:
    """只在有成交的日子评估（停牌日 close 被向前填充，收益恒为 0，会稀释 IC）。"""
    return panel["amount"] >= min_amount


def evaluate_all(panel, names: list[str] | None = None, horizon: int = 20,
                 min_amount: float = 30_000_000) -> pd.DataFrame:
    fwd = fe.forward_returns(panel["close"], horizon=horizon)
    mask = _eligible_mask(panel, min_amount)
    rows = []
    for name in (names or sorted(FACTOR_SPECS)):
        df = store_factor.load(name)
        if df is None:
            continue
        df = df.where(mask.reindex(index=df.index, columns=df.columns))
        cov = float(df.notna().mean().mean())
        r = fe.evaluate(df, fwd)
        rows.append({
            "factor": name,
            "category": FACTOR_SPECS[name].category if name in FACTOR_SPECS else "",
            "coverage": cov,
            "n_days": r["n_days"],
            "ic_mean": r["ic_mean"],
            "rank_ic": r["rank_ic_mean"],
            "icir": r["rank_icir"],
            "ic_t": r["rank_ic_t"],
            "pos_ratio": r["rank_ic_pos_ratio"],
            "top_bottom": r["q_top_minus_bottom"],
            "monotonic": r["q_monotonic"],
        })
    out = pd.DataFrame(rows)
    return out.set_index("factor") if len(out) else out


def _recompute_single(name: str, raw: pd.DataFrame) -> float:
    """只用单只标的的原始 K 线（≤ 当日）重算因子末值。与 factor_spec 的公式相互独立。"""
    c = raw["close"].astype(float)
    amt = raw["amount"].astype(float)
    turn = raw["turn"].astype(float) if "turn" in raw else pd.Series(np.nan, index=raw.index)
    ret = c / c.shift(1) - 1
    if name.startswith("mom_"):
        return float(c.iloc[-1] / c.iloc[-1 - int(name[4:])] - 1)
    if name.startswith("rev_"):
        return float(c.iloc[-1 - int(name[4:])] / c.iloc[-1] - 1)
    if name.startswith("vol_"):
        return float(np.log(c / c.shift(1)).iloc[-int(name[4:]):].std(ddof=1))
    if name == "turn_mean_20":
        return float(turn.iloc[-20:].mean())
    if name == "turn_ratio_5_60":
        return float(turn.iloc[-5:].mean() / turn.iloc[-60:].mean() - 1)
    if name == "amihud_20":
        ratio = (ret.abs() / amt.replace(0, np.nan) * 1e9).iloc[-20:]
        return float(ratio.mean())
    raise ValueError(f"未知因子 {name}")


def pit_check(n_codes: int = 10, n_dates: int = 20, seed: int = 7) -> dict:
    """落盘值 vs 用截至当日的原始 K 线独立重算值，逐格核对。"""
    from data.store import load as store_load

    names = sorted(FACTOR_SPECS)
    stored = {name: store_factor.load(name) for name in names}   # 每个因子只读一次
    any_factor = stored[names[0]]
    rng = np.random.default_rng(seed)
    codes = list(rng.choice(any_factor.columns, size=min(n_codes, len(any_factor.columns)), replace=False))
    dates = list(rng.choice(np.arange(130, len(any_factor.index)), size=min(n_dates, len(any_factor.index) - 130),
                            replace=False))
    checked = mismatches = skipped = 0
    records = []
    cal = any_factor.index                                   # 交易日历
    for code in codes:
        raw = store_load(str(code))
        if raw is None or raw.empty:
            skipped += 1
            continue
        # 按面板口径对齐到交易日历：窗口按交易日计数，停牌日（整行缺失）价格沿用前值、换手率为空
        raw = raw.reindex(cal)
        raw["close"] = raw["close"].ffill()
        for di in dates:
            date = cal[di]
            hist = raw.loc[:date]
            if len(hist) < 125:
                skipped += 1
                continue
            for name in names:
                s = stored[name]
                got = s.loc[date, str(code)] if date in s.index and str(code) in s.columns else np.nan
                exp = _recompute_single(name, hist)
                if np.isnan(got) and np.isnan(exp):
                    continue
                checked += 1
                if not np.isclose(float(got), exp, rtol=2e-3, atol=1e-6):
                    mismatches += 1
                    records.append((name, str(code), str(date.date()), float(got), exp))
    return {"codes": len(codes), "dates": len(dates), "checked": checked,
            "mismatches": mismatches, "skipped": skipped, "ok": mismatches == 0, "records": records}


def _fmt(df: pd.DataFrame) -> str:
    cols = ["category", "coverage", "rank_ic", "icir", "ic_t", "pos_ratio", "top_bottom", "monotonic"]
    d = df[cols].copy()
    for c in ("coverage", "rank_ic", "icir", "pos_ratio", "top_bottom"):
        d[c] = d[c].map(lambda x: "" if pd.isna(x) else f"{x:.3f}")
    d["ic_t"] = d["ic_t"].map(lambda x: "" if pd.isna(x) else f"{x:.2f}")
    d["monotonic"] = d["monotonic"].map(lambda x: "是" if x else "否")
    return d.to_string()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="因子评估报告")
    ap.add_argument("--horizon", type=int, default=20, help="未来收益窗口（交易日）")
    ap.add_argument("--pit-check", action="store_true", help="同时做落盘值独立重算核对")
    args = ap.parse_args(argv)

    if not fe.selftest():
        print("评估口自检未通过，停止评估")
        return 1

    panel = load_panel(fields=REQUIRED_FIELDS)
    print(f"面板 {panel.dates[0].date()} ~ {panel.dates[-1].date()}，{len(panel.codes)} 只，未来收益窗口 {args.horizon} 日\n")
    df = evaluate_all(panel, horizon=args.horizon)
    if df.empty:
        print("factor 域为空，请先运行 python main.py init-factor")
        return 1
    text = _fmt(df)
    print(text)
    lines = [
        "# 因子评估报告",
        "",
        f"- 面板区间：{panel.dates[0].date()} ~ {panel.dates[-1].date()}，{len(panel.codes)} 只标的",
        f"- 未来收益窗口：{args.horizon} 个交易日；只在当日成交额 ≥ 3000 万的标的上计算",
        "- IC 为逐日横截面相关系数；`rank_ic` 为 RankIC 均值，`icir` 为均值/标准差，`ic_t` 为 t 值",
        "- `top_bottom` 为因子最高组减最低组的平均未来收益；未扣除交易成本",
        "",
        "| 因子 | 类别 | 覆盖率 | RankIC | ICIR | t 值 | IC 为正比例 | 高减低 | 分组单调 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for name, r in df.iterrows():
        lines.append(
            f"| {name} | {r['category']} | {r['coverage']:.1%} | {r['rank_ic']:+.4f} | {r['icir']:.3f} | "
            f"{r['ic_t']:.2f} | {r['pos_ratio']:.0%} | {r['top_bottom']:+.4f} | {'是' if r['monotonic'] else '否'} |"
        )
    if args.pit_check:
        res = pit_check()
        print(f"\n落盘值独立重算核对：{res}")
        lines += ["", f"落盘值独立重算核对：检查 {res['checked']} 格，不一致 {res['mismatches']} 格"
                      + ("" if res["ok"] else "（未通过）")]
    lines += ["", "> 仅供研究参考，不构成投资建议。"]
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text("\n".join(lines), encoding="utf-8")
    print(f"\n报告已写入 {REPORT_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
