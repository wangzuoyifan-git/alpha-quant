"""
fundamental 域下载器

负责下载 BaoStock 季频财务数据：
  - profit   盈利能力
  - balance  资产负债
  - cashflow 现金流
  - growth   成长能力
  - dupont   杜邦分析

用法:
  dl = FundamentalDownloader()
  dl.init_db(start_year=2024)   # 全量初始化（近N年）
  dl.update_db()                 # 增量更新（每季度）
"""
import logging
import socket
import sys
import time
from datetime import datetime
from typing import Optional

import pandas as pd

import data.store_fundamental as store

logger = logging.getLogger(__name__)

# 财务数据类型 -> BaoStock 查询函数名
QUERY_FUNCS = {
    "profit":   "query_profit_data",
    "balance":  "query_balance_data",
    "cashflow": "query_cash_flow_data",
    "growth":   "query_growth_data",
    "dupont":   "query_dupont_data",
}

DEFAULT_START_YEAR = 2024


def _log(msg: str):
    ts = datetime.now().strftime("%H:%M:%S")
    print(f"[{ts}] {msg}", flush=True)
    logger.info(msg)


_LOGIN_FAILED = "BaoStock 登录失败（www.baostock.com:10030 不可达或服务异常），中止财务数据更新"

# BaoStock 会话会在批量请求中途失效，之后不抛异常、只返回空（2026-12-20 实测）。
# 连续取空达到该数量时重新登录；一轮结束后对取空的股票再抓一次。
EMPTY_STREAK_RELOGIN = 20
RELOGIN_WAIT = 15          # 重新登录前的暂停秒数


def _warn(msg: str):
    """告警同时输出到标准输出：季度脚本经 `python -c` 调用，没有配置日志，只写日志会看不到。"""
    print(f"[{datetime.now().strftime('%H:%M:%S')}] [警告] {msg}", flush=True)
    logger.warning(msg)


def _print_bar(done: int, total: int, ok: int, skip: int, fail: int,
               elapsed: float, prefix: str = "下载进度", empty: int = 0):
    pct = done / max(total, 1)
    bar = "█" * int(28 * pct) + "░" * (28 - int(28 * pct))
    eta = elapsed / done * (total - done) if done > 0 else 0
    line = (f"{prefix} [{bar}] {done}/{total}"
            f"  新增:{ok} 跳过:{skip} 失败:{fail} 空:{empty}"
            f"  已用:{elapsed:.0f}s ETA:{eta:.0f}s")
    if sys.stdout.isatty():
        sys.stdout.write(f"\r{line}   ")
        sys.stdout.flush()
    else:
        if done % 500 == 0 or done == total:
            _log(line)


def _today() -> datetime:
    """当前时间（单独成函数，便于测试冻结）。"""
    return datetime.now()


def _current_quarter() -> tuple[int, int]:
    """返回当前季度 (year, quarter)"""
    now = _today()
    return now.year, (now.month - 1) // 3 + 1


def _quarters_range(start_year: int, start_q: int = 1) -> list[tuple[int, int]]:
    """生成从 (start_year, start_q) 到当前季度的列表"""
    cur_year, cur_q = _current_quarter()
    quarters = []
    y, q = start_year, start_q
    while (y, q) <= (cur_year, cur_q):
        quarters.append((y, q))
        q += 1
        if q > 4:
            q = 1
            y += 1
    return quarters


class FundamentalDownloader:

    def __init__(self):
        self._bs = None

    def init_db(self,
                start_year: int = DEFAULT_START_YEAR,
                data_types: Optional[list] = None,
                force: bool = False) -> None:
        """
        全量初始化财务数据。
        start_year: 起始年份（默认2024）
        data_types: 下载类型列表，默认全部
        force: 强制重新下载已有数据
        """
        data_types = data_types or list(QUERY_FUNCS.keys())
        quarters = _quarters_range(start_year)

        _log("=" * 55)
        _log(f"Fundamental 域初始化  {start_year}Q1 ~ 今")
        _log(f"类型: {', '.join(data_types)}  季度数: {len(quarters)}")
        _log("=" * 55)

        # 获取股票列表
        codes = self._get_stock_codes()
        _log(f"股票列表: {len(codes)} 只")

        for dtype in data_types:
            _log(f"\n--- {dtype} ---")
            self._download_type(codes, dtype, quarters, force=force)

        _log("\nFundamental 域初始化完成！")
        self._print_stats()

    def update_db(self, data_types: Optional[list] = None, incremental: bool = False) -> None:
        """
        增量更新：补全从应披露报告期到当前季度的数据。
        每季度末（4月/8月/10月/次年1月）运行。

        窗口从"当前应披露的报告期"起算，而不是只取最近两个季度：
        1 月份运行时最近两个季度是四季度和次年一季度，四季报尚未披露，
        此前漏掉的三季报就永远补不回来。

        更新的类型在结束后按新鲜度复检，仍未达到应披露报告期时抛出 RuntimeError。

        incremental=True 时只请求本地最新报告期还没达到应披露报告期的股票，已达到的不再请求。
        每日更新使用这种方式；季度脚本使用全量方式。
        """
        data_types = data_types or list(QUERY_FUNCS.keys())
        cur_year, cur_q = _current_quarter()
        exp = store.expected_report_period(_today())
        start_year, start_q = int(exp[:4]), (int(exp[5:7]) - 1) // 3 + 1
        quarters = [(y, q) for y in range(start_year, cur_year + 1) for q in range(1, 5)
                    if (start_year, start_q) <= (y, q) <= (cur_year, cur_q)]

        _log(f"Fundamental 域增量更新  当前季度: {cur_year}Q{cur_q}  "
             f"更新范围: {start_year}Q{start_q} ~ {cur_year}Q{cur_q}")

        codes = self._get_stock_codes()

        for dtype in data_types:
            _log(f"\n--- 更新 {dtype} ---")
            self._download_type(codes, dtype, quarters, incremental=incremental, expected=exp)

        self._verify_fresh(data_types)
        _log("Fundamental 域更新完成！")

    def _verify_fresh(self, data_types: list) -> None:
        """更新后按应披露报告期复检；仍有未达标的类型时抛错，让调用方把这次更新记为失败。

        2026-11-10 的运行里资产负债类整类没取到三季报，却因为没有异常而显示「完成」。
        """
        res = store.freshness(data_types, as_of=_today())
        stale = {t: r for t, r in res.items() if r["total"] == 0 or r["coverage"] < store.MIN_COVERAGE}
        if not stale:
            return
        detail = "，".join(
            f"fundamental/{t} 达标 {r['ok']}/{r['total']}"
            f"（应披露报告期 {r['expected']}，最新 {r['latest'] or '无数据'}）"
            for t, r in stale.items())
        logger.warning("Fundamental 域更新后仍未达标: %s", detail)
        raise RuntimeError(f"财务比率库更新后仍未达标: {detail}")

    # ------------------------------------------------------------------
    # 内部实现
    # ------------------------------------------------------------------

    def _set_bs_timeout(self, seconds: float) -> None:
        """借用 KlineDownloader 的 baostock timeout patch"""
        from data.downloader import KlineDownloader
        _helper = KlineDownloader.__new__(KlineDownloader)
        _helper._set_bs_timeout(seconds)

    def _bs_login_with_timeout(self, timeout_sec: int = 30) -> bool:
        """带超时的 baostock login，防止死循环"""
        import baostock as bs
        import threading

        result = {"success": False, "error": None}

        def _do_login():
            try:
                rs = bs.login()
                result["success"] = (rs.error_code == "0")
                result["error"] = rs.error_msg
            except Exception as e:
                result["error"] = str(e)

        t = threading.Thread(target=_do_login, daemon=True)
        t.start()
        t.join(timeout=timeout_sec)
        if t.is_alive():
            logger.warning(f"baostock login 超时（{timeout_sec}s），强制继续")
            return False
        return result["success"]

    def _get_stock_codes(self) -> list[str]:
        """从 baostock 获取 A 股代码列表"""
        import baostock as bs

        socket.setdefaulttimeout(60)
        ok = self._bs_login_with_timeout(30)
        if not ok:
            # 重试一次
            time.sleep(3)
            ok = self._bs_login_with_timeout(30)
        if not ok:
            raise RuntimeError(_LOGIN_FAILED)
        self._set_bs_timeout(60)
        socket.setdefaulttimeout(None)
        try:
            rs = bs.query_stock_basic()
            codes = []
            while rs.error_code == "0" and rs.next():
                row = rs.get_row_data()
                full_code, _name, _ipo, _out, typ, status = row
                if status != "1" or typ != "1":
                    continue
                code = full_code.split(".")[1]
                if code[0] not in ("0", "3", "6"):
                    continue
                codes.append(code)
            return codes
        finally:
            bs.logout()
            time.sleep(3)

    def _relogin(self) -> None:
        """退出登录、暂停后重新登录；登录失败立即中止，不在失效的会话上继续空转。"""
        import baostock as bs

        try:
            bs.logout()
        except Exception:
            pass
        time.sleep(RELOGIN_WAIT)
        if not self._bs_login_with_timeout(20):
            bs.logout()
            raise RuntimeError(_LOGIN_FAILED)
        self._set_bs_timeout(10)

    def _fetch_one(self, bs_code: str, func_name: str,
                   quarters: list[tuple[int, int]]):
        """抓取一只股票在给定季度窗口内的数据。

        返回 (状态, 接口报错次数, 行列表, 字段列表)。
        状态：ok 取到数据；empty 请求完成但一行都没有；fail 请求抛出异常。
        """
        import baostock as bs

        all_rows, all_fields, errors = [], None, 0
        try:
            for year, quarter in quarters:
                rs = getattr(bs, func_name)(code=bs_code, year=year, quarter=quarter)
                if rs.error_code != "0":
                    errors += 1
                    logger.debug("%s %s %sQ%s 接口返回错误: %s %s",
                                 bs_code, func_name, year, quarter, rs.error_code, rs.error_msg)
                    continue
                if all_fields is None:
                    all_fields = rs.fields
                while rs.next():
                    all_rows.append(rs.get_row_data())
        except Exception as e:
            logger.debug(f"{bs_code} {func_name} 失败: {e}")
            return "fail", errors, [], None
        if all_rows and all_fields:
            return "ok", errors, all_rows, all_fields
        return "empty", errors, [], None

    def _download_type(self, codes: list[str], dtype: str,
                       quarters: list[tuple[int, int]],
                       force: bool = False,
                       incremental: bool = False,
                       expected: Optional[str] = None) -> None:
        """下载指定类型的所有股票在 quarters 窗口内的数据。

        incremental=True 时，本地最新报告期已达到 expected（应披露报告期）的股票不再请求。
        一轮结束后，对没有取到数据的股票重新登录后再抓一次（只补抓一轮）。
        """
        func_name = QUERY_FUNCS[dtype]
        total = len(codes)
        ok = skip = fail = empty = 0
        t0 = time.time()

        # 确定每只股票需要下载的季度
        todo: list[tuple[str, list[tuple[int, int]]]] = []
        for code in codes:
            if incremental and expected and (store.last_date(code, dtype) or "") >= expected:
                skip += 1
                continue
            pending = quarters
            if not force and store.exists(code, dtype):
                ld = store.last_date(code, dtype)
                if ld:
                    ld_q = (int(ld[5:7]) - 1) // 3 + 1
                    pending = [(y, q) for y, q in quarters if (y, q) > (int(ld[:4]), ld_q)]
            if pending:
                todo.append((code, pending))
            else:
                skip += 1
        if incremental:
            _log(f"[{dtype}] 增量：已达标 {skip} 只不再请求，待补 {len(todo)} 只")
        if not todo:
            _log(f"[{dtype}] 完成: 新增=0 跳过={skip} 失败=0 空=0")
            return

        time.sleep(2)
        socket.setdefaulttimeout(10)
        # 登录失败必须立即中止：继续循环会让每只股票都等到超时，全市场要跑数天且一只也拿不到数据
        if not self._bs_login_with_timeout(20):
            import baostock as bs
            bs.logout()
            raise RuntimeError(_LOGIN_FAILED)
        self._set_bs_timeout(10)

        api_errors = 0
        retry: list[tuple[str, list[tuple[int, int]]]] = []
        try:
            streak = 0
            for i, (code, pending) in enumerate(todo):
                bs_code = f"{'sh' if code.startswith('6') else 'sz'}.{code}"
                status, errs, rows, fields = self._fetch_one(bs_code, func_name, pending)
                api_errors += errs
                if status == "ok":
                    store.save(code, pd.DataFrame(rows, columns=fields), dtype)
                    ok += 1
                elif status == "fail":
                    fail += 1
                else:
                    retry.append((code, pending))
                streak = streak + 1 if status == "empty" else 0
                if status == "empty" and streak >= EMPTY_STREAK_RELOGIN:
                    _warn(f"[fundamental/{dtype}] 连续 {streak} 只股票未取到数据，判断为会话失效，重新登录 BaoStock")
                    self._relogin()
                    streak = 0
                _print_bar(skip + i + 1, total, ok, skip, fail,
                           time.time() - t0, prefix=f"[{dtype}]", empty=len(retry))

            if retry:
                _warn(f"[fundamental/{dtype}] 第一轮有 {len(retry)} 只股票未取到数据，重新登录后补抓一轮")
                self._relogin()
                still = []
                for j, (code, pending) in enumerate(retry):
                    bs_code = f"{'sh' if code.startswith('6') else 'sz'}.{code}"
                    status, errs, rows, fields = self._fetch_one(bs_code, func_name, pending)
                    api_errors += errs
                    if status == "ok":
                        store.save(code, pd.DataFrame(rows, columns=fields), dtype)
                        ok += 1
                    elif status == "fail":
                        fail += 1
                    else:
                        still.append(code)
                    _print_bar(skip + len(todo) + j + 1, total + len(retry), ok, skip, fail,
                               time.time() - t0, prefix=f"[{dtype} 补抓]", empty=len(still))
                empty = len(still)
        finally:
            import baostock as bs
            bs.logout()

        if sys.stdout.isatty():
            print()
        _log(f"[{dtype}] 完成: 新增={ok} 跳过={skip} 失败={fail} 空={empty}")
        if api_errors:
            _warn(f"[fundamental/{dtype}] 接口报错 {api_errors} 次，对应季度未取到数据")
        if empty:
            _warn(f"[fundamental/{dtype}] 有 {empty} 只股票在更新窗口 {quarters[0][0]}Q{quarters[0][1]} ~ "
                  f"{quarters[-1][0]}Q{quarters[-1][1]} 内未取到任何数据（接口返回空，不计入跳过）")

    def _print_stats(self) -> None:
        s = store.stats()
        _log("Fundamental 域统计:")
        for dtype, info in s.items():
            _log(f"  {dtype:10s}: {info['count']:5d}只  {info['size_mb']:.1f}MB")
