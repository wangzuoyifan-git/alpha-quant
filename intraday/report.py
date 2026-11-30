"""终端渲染：rich 表格 + JSON。所有输出都带来源、时点与口径提示。"""
from __future__ import annotations

import json
import math
from typing import Any

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

console = Console()


def dump(obj: Any) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2, default=_default))


def _default(o):
    if isinstance(o, float) and (math.isnan(o) or math.isinf(o)):
        return None
    return str(o)


def pct(v, digits=2) -> str:
    return "-" if v is None or (isinstance(v, float) and math.isnan(v)) else f"{v:.{digits}f}%"


def num(v, digits=2) -> str:
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "-"
    return f"{v:,.{digits}f}"


def compact(v, digits=2) -> str:
    """表格内紧凑数值：不加千分位，避免窄终端把数字截断成 '3,608.…'。"""
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "-"
    return f"{v:.{digits}f}"


def yi(v) -> str:
    """金额（元）转亿元。"""
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "-"
    return f"{v / 1e8:,.2f} 亿"


def _header(meta: dict) -> None:
    parts = [f"数据日期 [bold]{meta.get('data_date', '-')}[/bold]"]
    if meta.get("is_replay"):
        parts.append("[yellow]最近交易日回放（非实时）[/yellow]")
    st = meta.get("state") or {}
    parts.append(f"状态 {st.get('label', '-')}")
    parts.append(f"取数 {meta.get('fetched_at', '-')}")
    console.print(" · ".join(parts))
    if meta.get("source"):
        console.print(f"[dim]来源：{meta['source']}[/dim]")


def _caveats(items: list[str]) -> None:
    for c in items or []:
        console.print(f"[dim]· {c}[/dim]")


def render_open_volume(result: dict, as_json: bool = False) -> None:
    if as_json:
        dump(result)
        return
    if "cn" in result and "hk" in result:
        for m in ("cn", "hk"):
            _render_one_open(result[m])
        return
    _render_one_open(result)


def _render_one_open(r: dict) -> None:
    if r.get("error"):
        console.print(Panel(f"[red]{r['error']}[/red]", title=r.get("market_name", "")))
        _caveats(r.get("caveats"))
        return
    console.print(Panel(f"[bold]{r['market_name']} 开盘半小时成交量[/bold]  "
                        f"截至 {r['cutoff_bar']}", expand=False))
    _header(r)
    t = r["today"]
    h = r["history"]["amount"]
    hv = r["history"]["volume"]
    console.print(f"  基准：{' + '.join(b['name'] for b in r['bench'])}")
    console.print(f"  当日累计成交额 [bold]{yi(t['amount'])}[/bold]  "
                  f"成交量 {num(t['volume'], 0)} {r.get('volume_unit', '')}  "
                  f"K线根数（各基准合计）{t['bars']}")
    if h.get("n", 0) == 0:
        console.print("[yellow]  历史样本不足，暂不做分位判断[/yellow]")
        _caveats(r.get("caveats"))
        return

    tbl = Table(title=f"与近 {h['n']} 个交易日同窗口比对", show_header=True)
    tbl.add_column("指标")
    tbl.add_column("当日")
    tbl.add_column("历史均值")
    tbl.add_column("历史中位")
    tbl.add_column("分位")
    tbl.add_column("偏离均值")
    tbl.add_row("成交额", yi(t["amount"]), yi(h["mean"]), yi(h["median"]),
                pct(h["pct_rank"], 0), pct((h["vs_mean"] or 0) * 100))
    unit_short = "手" if r.get("market") == "cn" else "股"
    tbl.add_row(f"成交量({unit_short})", num(t["volume"], 0), num(hv.get("mean"), 0),
                num(hv.get("median"), 0), pct(hv.get("pct_rank"), 0),
                pct((hv.get("vs_mean") or 0) * 100))
    console.print(tbl)

    series = r["history"]["series"]
    if series:
        st = Table(title="近 12 个交易日成交额（同窗口）")
        st.add_column("日期")
        st.add_column("成交额")
        st.add_column("相对均值")
        for x in series:
            st.add_row(x["date"], yi(x["amount"]),
                       pct((x["vs_mean"] or 0) * 100))
        console.print(st)
    _caveats(r.get("caveats"))


def render_sector(r: dict, as_json: bool = False) -> None:
    if as_json:
        dump(r)
        return
    if r.get("error"):
        console.print(Panel(f"[red]{r['error']}[/red]", title="板块情绪"))
        for c in r.get("candidates") or []:
            console.print(f"  候选：{c['code']} {c['name']}")
        return
    b = r["board"]
    console.print(Panel(f"[bold]{b['name']}（{b['code']}）板块封单率 / 开盘率[/bold]  "
                        f"成分 {b['constituents']} 只", expand=False))
    _header(r)
    tbl = Table(title="当日指标 vs 历史")
    tbl.add_column("指标")
    tbl.add_column("当日")
    tbl.add_column("历史均值")
    tbl.add_column("历史中位")
    tbl.add_column("分位")
    tbl.add_column("样本天数")
    live = r["live"]
    hist = r["history"]
    for k, label in r["metric_names"].items():
        h = hist.get(k, {})
        v = live.get(k)
        is_count = k in ("limit_up_count", "broken_count")
        shown = num(v, 0) if is_count else pct(v)
        mean = num(h.get("mean"), 0) if is_count else pct(h.get("mean"))
        med = num(h.get("median"), 0) if is_count else pct(h.get("median"))
        tbl.add_row(label, shown, mean, med, pct(h.get("pct_rank"), 0),
                    str(h.get("n", 0)))
    console.print(tbl)
    snap = r.get("live_snapshot_gap")
    if snap:
        console.print(f"[dim]盘中实时快照参考（不参与分位）：高开率 "
                      f"{pct(snap['gap_up_rate'])} · 高开≥2% {pct(snap['gap_up_2pct'])} "
                      f"· 平均开盘涨幅 {pct(snap['avg_gap'])} · 有效样本 {snap['n']} 只[/dim]")

    top = r.get("top_limit_up") or []
    if top:
        tt = Table(title="板块内封单额 Top 10")
        tt.add_column("代码")
        tt.add_column("名称")
        tt.add_column("封单额")
        tt.add_column("首封")
        tt.add_column("连板")
        for x in top:
            raw = str(x.get("fbt") or "").zfill(6)
            fbt = f"{raw[:2]}:{raw[2:4]}:{raw[4:6]}" if raw.isdigit() else (x.get("fbt") or "-")
            tt.add_row(str(x.get("code")), str(x.get("name")),
                       yi(x.get("fund")), str(fbt),
                       str(x.get("lbc") or "-"))
        console.print(tt)
    console.print("[dim]来源：[/dim]")
    for k, v in (r.get("sources") or {}).items():
        console.print(f"[dim]  {k}: {v}[/dim]")
    _caveats(r.get("caveats"))


def render_realtime(r: dict, as_json: bool = False) -> None:
    if as_json:
        dump(r)
        return
    if r.get("error"):
        console.print(f"[red]{r['error']}[/red]")
        return
    q = r["quote"]
    console.print(Panel(f"[bold]{r['name']}（{r['code']}）实时 K 线与资金[/bold]  "
                        f"{r['kline']['period']}", expand=False))
    console.print(f"状态 {r['state']['label']} · 取数 {r['fetched_at']}")
    if q:
        chg = q.get("pct_chg")
        color = "red" if (chg or 0) >= 0 else "green"
        op, amt = q.get("open"), q.get("amount")
        op_s = num(op) if op and op > 0 else "[dim]待产生[/dim]"
        amt_s = yi(amt) if amt and amt > 0 else "[dim]待产生[/dim]"
        console.print(f"  现价 [{color}]{num(q.get('price'))}[/{color}]  "
                      f"涨跌幅 [{color}]{pct(chg)}[/{color}]  "
                      f"今开 {op_s}  昨收 {num(q.get('preclose'))}")
        bid = q.get("bid1") or 0
        book = (f"  买一 {num(bid)}×{num(q.get('bid1_vol'), 0)}"
                f"  卖一 {num(q.get('ask1'))}×{num(q.get('ask1_vol'), 0)}") if bid > 0 else ""
        console.print(f"  成交额 {amt_s}{book}  [dim]快照时间 {q.get('time')}[/dim]")
        if (not op or op <= 0) or (not amt or amt <= 0):
            console.print("[dim]  · 竞价/未连续成交时段，行情商快照部分字段为 0，已隐去而非按 0 展示[/dim]")

    bars = r["kline"]["bars"]
    console.print(f"[dim]K线来源：{r['kline']['source'] or '无'}[/dim]")
    if bars:
        kt = Table(title=f"最近 {len(bars)} 根 K 线（成交额单位：亿元）")
        kt.add_column("时间", no_wrap=True)
        for c in ("开", "高", "低", "收", "量(手)", "额(亿)"):
            kt.add_column(c, no_wrap=True)
        for x in bars[-min(len(bars), 20):]:
            t = str(x.get("time"))
            t = t[5:] if len(t) >= 16 else t
            amt = x.get("amount")
            kt.add_row(t, compact(x.get("open")), compact(x.get("high")),
                       compact(x.get("low")), compact(x.get("close")),
                       compact(x.get("volume"), 0),
                       compact(amt / 1e8 if amt is not None else None, 2))
        console.print(kt)

    flow = r["fund_flow"]
    daily = flow.get("daily") or []
    if daily:
        ft = Table(title="近 N 日资金流（元，东财推算口径）")
        ft.add_column("日期")
        ft.add_column("主力净额")
        ft.add_column("超大单")
        ft.add_column("大单")
        ft.add_column("主力净占比")
        for x in daily[-10:]:
            main = x.get("主力净额")
            color = "red" if (main or 0) >= 0 else "green"
            ft.add_row(x["date"], f"[{color}]{yi(main)}[/{color}]",
                       yi(x.get("超大单净额")), yi(x.get("大单净额")),
                       pct(x.get("主力净占比")))
        console.print(ft)
    intra = flow.get("intraday") or []
    if intra:
        console.print(f"当日分时资金流 {len(intra)} 条，最新："
                      f"{intra[-1]['time']} 主力累计 {yi(intra[-1].get('主力净额'))}")
    console.print("[dim]来源：[/dim]")
    for k, v in (r.get("sources") or {}).items():
        console.print(f"[dim]  {k}: {v}[/dim]")
    _caveats(r.get("caveats"))


def render_status(r: dict, as_json: bool = False) -> None:
    if as_json:
        dump(r)
        return
    console.print(Panel("[bold]盘中数据通道自检[/bold]", expand=False))
    t = Table()
    t.add_column("通道")
    t.add_column("状态")
    t.add_column("明细")
    for k, v in (r.get("probe") or {}).items():
        t.add_row(k, "[green]OK[/green]" if v["ok"] else "[red]FAIL[/red]",
                  str(v.get("rows", v.get("error"))))
    console.print(t)
    for m in ("cn", "hk"):
        st = r.get("session", {}).get(m, {})
        console.print(f"  {st.get('market_name', m)}：{st.get('label')} "
                      f"· 截止 {st.get('cutoff')} · {st.get('now')}")
    console.print(f"[dim]本地快照库：{r.get('db', {})}[/dim]")
    _caveats(r.get("caveats"))
