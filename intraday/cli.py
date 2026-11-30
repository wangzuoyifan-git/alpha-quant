"""intraday 命令族的 CLI 编排（main.py 只做参数注册与转发）。"""
from __future__ import annotations

from . import history, open_volume, realtime, report, sector, session, sources


def run(ns) -> None:
    action = getattr(ns, "intraday_action", None)
    as_json = bool(getattr(ns, "json", False))
    try:
        if action == "openvol":
            market = getattr(ns, "market", "both")
            kw = dict(days=getattr(ns, "days", 20),
                      asof=getattr(ns, "date", None),
                      do_snapshot=not getattr(ns, "no_snapshot", False))
            if market == "both":
                res = open_volume.analyze_both(**kw)
            else:
                res = open_volume.analyze(market, **kw)
            report.render_open_volume(res, as_json)

        elif action == "sector":
            board = getattr(ns, "board", None) or getattr(ns, "name", None)
            if not board:
                print("请指定板块：--board BK0447 或 --name 半导体")
                return
            report.render_sector(
                sector.analyze(board, days=getattr(ns, "days", 20),
                               asof=getattr(ns, "date", None)), as_json)

        elif action == "realtime":
            report.render_realtime(
                realtime.analyze(
                    code=ns.code, market=getattr(ns, "market", "cn"),
                    period=getattr(ns, "period", "m5"),
                    bars=getattr(ns, "bars", 20),
                    with_flow=not getattr(ns, "no_flow", False),
                    daily_flow=getattr(ns, "daily_flow", 5),
                    as_index=bool(getattr(ns, "index", False)),
                ), as_json)

        elif action == "snapshot":
            market = getattr(ns, "market", "both")
            markets = ("cn", "hk") if market == "both" else (market,)
            out = {}
            for m in markets:
                out[m] = open_volume.snapshot(m, "10:00")
            out["db"] = history.stats()
            if as_json:
                report.dump(out)
            else:
                for m in markets:
                    print(f"  {session.SESSIONS[m]['name']}：写入 {out[m]} 条日频曲线")
                print(f"  本地快照库 {out['db']['db_path']}  "
                      f"open_volume={out['db']['open_volume']}  "
                      f"zt_daily={out['db']['zt_daily']}  "
                      f"sector_daily={out['db']['sector_daily']}")

        elif action == "status":
            res = {
                "probe": sources.probe(),
                "session": {m: session.session_state(m) for m in ("cn", "hk")},
                "db": history.stats(),
                "caveats": [
                    "通道均为免鉴权公开接口；腾讯自选股 MCP 仅供 WorkBuddy 会话内调用",
                    "盘前/休市时涨停池、实时资金流、今开字段为空属正常",
                    "数据源分歧时以交易所/官方公告为准；本工具不做投资建议",
                ],
            }
            report.render_status(res, as_json)

        elif action == "boards":
            q = getattr(ns, "query", "") or ""
            res = sector.resolve_board(q)
            if as_json:
                report.dump(res)
            else:
                if not res["candidates"] and res["code"]:
                    print(f"  {res['code']}  {res['name']}")
                for c in res.get("candidates") or []:
                    print(f"  {c['code']}  {c['name']}")
                if not res["code"] and not res["candidates"]:
                    print("  未找到匹配板块，请换关键词或直接用 BK 代码")

        else:
            print("用法: python main.py intraday {openvol|sector|realtime|snapshot|status|boards} -h")
    except KeyboardInterrupt:
        print("\n已中断")
    except Exception as e:  # noqa: BLE001 - CLI 顶层统一兜底，避免抛栈
        print(f"[intraday] 执行失败：{type(e).__name__}: {e}")
        print("可先用 `python main.py intraday status` 检查数据通道；"
              "或加 --json 查看结构化错误信息")
