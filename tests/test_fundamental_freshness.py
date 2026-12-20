"""
test_fundamental_freshness.py — 财务比率库新鲜度判定与下载器行为

背景（2026-12-20 实测）：A 股财务比率库的资产负债类全部停在 2026 一季报、利润类多数停在半年报，
两个月无人发现。原因是三处新鲜度检查各有盲区：
  - data-status 按"距今天数"判断，季频数据永远红叉，无区分度
  - agent_tools.check_data_freshness 对财务只取一只股票的日期，不判过期
  - 扫描器只取前三只股票，阈值用"本月 1 日"近似
统一改为按"当前应披露的报告期"计算达标比例（见 docs/data.md 2.3 节）。
"""
import logging
import socket
import sys
import types
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import data.store_fundamental as sf
import data.downloader_fundamental as dlf


# ---------------------------------------------------------------- 夹具

@pytest.fixture
def fund_dir(tmp_path, monkeypatch):
    """临时财务库目录；每类一只股票都不建，由各用例按需写入。"""
    base = tmp_path / "fundamental"
    monkeypatch.setattr(sf, "BASE_DIR", base)
    return base


def _write(code, dtype, last, start="2024-03-31"):
    """写入一只股票的季度序列，报告期从 start 到 last。"""
    idx = pd.date_range(start, last, freq="QE-DEC") if last >= start else pd.DatetimeIndex([last])
    (sf.BASE_DIR / dtype).mkdir(parents=True, exist_ok=True)      # 存储层写入前不自动建目录
    sf.save(code, pd.DataFrame({"roeAvg": np.arange(len(idx), dtype=float)}, index=idx), dtype)


@pytest.fixture
def mixed_library(fund_dir):
    """复刻实测停更形态：利润类齐全、资产负债类停在半年报、现金流类目录为空。"""
    for i in range(8):
        _write(f"6000{i:02d}", "profit", "2026-09-30")
        _write(f"6000{i:02d}", "balance", "2026-09-30")
    for i in range(8, 10):
        _write(f"6000{i:02d}", "profit", "2026-09-30")
        _write(f"6000{i:02d}", "balance", "2026-06-30")      # 未到三季报
    return fund_dir


@pytest.fixture(autouse=True)
def _restore_socket_timeout():
    """下载器会改全局 socket 超时且不恢复，避免影响其它测试。"""
    before = socket.getdefaulttimeout()
    yield
    socket.setdefaulttimeout(before)


# ---------------------------------------------------------------- 应披露报告期

class TestExpectedReportPeriod:
    def test_boundaries(self):
        cases = {
            date(2026, 4, 30): "2025-09-30",    # 年报/一季报当天截止，尚不要求
            date(2026, 5, 1): "2026-03-31",
            date(2026, 8, 31): "2026-03-31",
            date(2026, 9, 1): "2026-06-30",
            date(2026, 10, 31): "2026-06-30",
            date(2026, 11, 1): "2026-09-30",
            date(2026, 12, 20): "2026-09-30",
            date(2027, 1, 15): "2026-09-30",
        }
        for as_of, want in cases.items():
            assert sf.expected_report_period(as_of) == want, as_of

    def test_default_is_today(self):
        today = date.today()
        assert sf.expected_report_period() == sf.expected_report_period(today)

    def test_accepts_date_string(self):
        assert sf.expected_report_period("2026-12-20") == "2026-09-30"


# ---------------------------------------------------------------- 覆盖率

class TestFreshness:
    def test_reports_coverage_and_stale_per_type(self, mixed_library):
        out = sf.freshness(as_of=date(2026, 12, 20))
        assert out["profit"]["coverage"] == 1.0 and out["profit"]["stale"] is False
        assert out["balance"]["coverage"] == 0.8 and out["balance"]["stale"] is True
        assert out["balance"]["expected"] == "2026-09-30"
        assert out["balance"]["latest"] == "2026-09-30"            # 取抽样中的最新日期

    def test_empty_type_is_stale(self, mixed_library):
        out = sf.freshness(as_of=date(2026, 12, 20))
        assert out["cashflow"]["total"] == 0 and out["cashflow"]["stale"] is True

    def test_not_stale_right_after_disclosure_window(self, fund_dir):
        """9/1 起只要求半年报：停在半年报的库在 9 月不算过期，11 月才算。"""
        _write("600000", "balance", "2026-06-30")
        assert sf.freshness(["balance"], as_of=date(2026, 9, 15))["balance"]["stale"] is False
        assert sf.freshness(["balance"], as_of=date(2026, 11, 15))["balance"]["stale"] is True

    def test_sampling_is_even_and_capped(self, fund_dir):
        for i in range(1000):
            _write(f"{i:06d}", "profit", "2026-09-30")
        out = sf.freshness(["profit"], sample=100, as_of=date(2026, 12, 20))
        assert out["profit"]["total"] == 100 and out["profit"]["ok"] == 100

    def test_stale_types_lists_only_stale(self, mixed_library):
        assert sorted(sf.stale_types(as_of=date(2026, 12, 20))) == ["balance", "cashflow", "dupont", "growth"]


# ---------------------------------------------------------------- 调用方

def _isolate_other_domains(monkeypatch):
    """行情/宏观/资金流/日历置空，只保留财务库参与判定。"""
    import data.store as store
    import data.store_macro as store_macro
    import data.store_moneyflow as store_mf
    from data import store_meta
    monkeypatch.setattr(store, "list_codes", lambda *a, **k: [])
    monkeypatch.setattr(store_macro, "last_date", lambda *a, **k: None)
    monkeypatch.setattr(store_mf, "list_codes", lambda *a, **k: [])
    monkeypatch.setattr(store_meta, "load", lambda *a, **k: None)


class TestCheckDataFreshness:
    def test_stale_fundamental_reported_without_affecting_success(self, mixed_library, monkeypatch):
        _isolate_other_domains(monkeypatch)
        from agent_tools.data_tools import check_data_freshness
        res = check_data_freshness()
        assert res["success"] is True                          # 财务过期不改变 success
        assert "fundamental/profit" in res["domains"]         # 既有键保留
        assert "fundamental/balance" in res["stale"] and "fundamental/profit" not in res["stale"]


class TestScannerFreshness:
    def test_stale_fundamental_logged_not_raised(self, mixed_library, monkeypatch):
        _isolate_other_domains(monkeypatch)
        from engine.scanner import ScanEngine
        engine = ScanEngine.__new__(ScanEngine)                # 只用到方法，不构造数据抓取器
        stale = engine._check_data_freshness("2026-12-20", ["stock"])
        assert "fundamental/balance" in stale and "fundamental/profit" not in stale


class TestDataStatus:
    def test_fundamental_rows_judged_by_expected_period(self, mixed_library, monkeypatch):
        _isolate_other_domains(monkeypatch)
        import io
        import rich.console as rc
        buf = io.StringIO()
        real_console = rc.Console
        monkeypatch.setattr(rc, "Console",
                            lambda *a, **k: real_console(file=buf, width=200, force_terminal=False))

        from main import cmd_data_status
        cmd_data_status()
        text = buf.getvalue()
        lines = text.splitlines()
        assert "fundamental/profit" in text and "fundamental/balance" in text
        assert "fundamental/cashflow" in text                   # 空目录的类型也要出现，不能被静默跳过
        # 利润类齐全显示对勾，资产负债类停在半年报显示叉，且标出应披露的报告期
        row = next(ln for ln in lines if "fundamental/balance" in ln)
        assert "✗" in row and "8/10" in row and "80%" in row
        profit_row = next(ln for ln in lines if "fundamental/profit" in ln)
        assert "✓" in profit_row and "10/10" in profit_row
        assert "2026-09-30" in text                        # 标出应披露的报告期


# ---------------------------------------------------------------- 下载器

class _RS:
    def __init__(self, rows=(), fields=("code",), error_code="0", error_msg="success"):
        self._rows, self.fields = list(rows), list(fields)
        self.error_code, self.error_msg = error_code, error_msg
        self._cur = None

    def next(self):
        if not self._rows:
            return False
        self._cur = self._rows.pop(0)
        return True

    def get_row_data(self):
        return self._cur


@pytest.fixture
def fake_baostock(monkeypatch):
    """假的 BaoStock：记录调用，可指定登录失败、某接口返回错误码，或对指定股票返回空。"""
    mod = types.ModuleType("baostock")
    calls = types.SimpleNamespace(query=[], login=0, login_error="0", api_errors={}, empty_codes=set(),
                                  dead_after=None, served=0, revive=True)

    def _login():
        mod._calls.login += 1
        mod._calls.served = 0                       # 新会话从零计数
        return types.SimpleNamespace(error_code=mod._calls.login_error, error_msg="login failed")

    def _basic():
        rows = [["sh.600000", "A", "1999-01-01", "", "1", "1"], ["sz.000001", "B", "1991-01-01", "", "1", "1"]]
        return _RS(rows, fields=["code", "code_name", "ipoDate", "outDate", "type", "status"])

    def _query(fn_name):
        def _call(code, year, quarter):
            mod._calls.query.append((fn_name, code, year, quarter))
            err = mod._calls.api_errors.get(fn_name, "0")
            dead_after = mod._calls.dead_after
            if dead_after is not None and (not mod._calls.revive or mod._calls.login == 1) \
                    and mod._calls.served >= dead_after:
                rows = []                           # 会话失效：不抛异常，只返回空
            elif code in mod._calls.empty_codes:
                rows = []
            else:
                rows = [[code, f"{year}-{quarter * 3:02d}-30", "0.1"]]
            mod._calls.served += 1
            return _RS(rows, fields=["code", "statDate", "roeAvg"], error_code=err, error_msg="no data")
        return _call

    mod._calls = calls
    mod.login, mod.logout, mod.query_stock_basic = _login, lambda: None, _basic
    for name in dlf.QUERY_FUNCS.values():
        setattr(mod, name, _query(name))
    monkeypatch.setitem(sys.modules, "baostock", mod)
    return mod


class TestDownloader:
    def test_login_failure_aborts_without_querying(self, fake_baostock, fund_dir):
        fake_baostock._calls.login_error = "10002"
        with pytest.raises(RuntimeError, match="登录失败"):
            dlf.FundamentalDownloader().update_db(["profit"])
        assert fake_baostock._calls.query == []               # 端口不通时不逐只股票等待超时

    def test_stock_list_login_failure_aborts(self, fake_baostock, fund_dir):
        fake_baostock._calls.login_error = "10002"
        with pytest.raises(RuntimeError, match="登录失败"):
            dlf.FundamentalDownloader()._get_stock_codes()

    def test_update_window_starts_at_expected_report_period(self, fake_baostock, fund_dir, monkeypatch):
        """1 月份运行时四季报未披露，窗口必须回溯到三季报，否则漏掉的三季报永远补不回来。"""
        monkeypatch.setattr(dlf, "_today", lambda: date(2027, 1, 15))
        monkeypatch.setattr(dlf.time, "sleep", lambda s: None)
        dlf.FundamentalDownloader().update_db(["profit"])
        quarters = {(y, q) for _, _, y, q in fake_baostock._calls.query}
        assert (2026, 3) in quarters and (2027, 1) in quarters

    def test_api_error_counted_and_logged(self, fake_baostock, fund_dir, monkeypatch, caplog):
        fake_baostock._calls.api_errors["query_profit_data"] = "10001"
        monkeypatch.setattr(dlf.time, "sleep", lambda s: None)
        with caplog.at_level(logging.WARNING):
            with pytest.raises(RuntimeError, match="fundamental/profit"):
                dlf.FundamentalDownloader().update_db(["profit"])
        assert any("接口报错" in r.getMessage() and "profit" in r.getMessage() for r in caplog.records)

    # ---- 接口返回空（2026-11-10：资产负债类整类取不到数据，当次却显示完成）

    def _fast(self, monkeypatch, fake_baostock):
        monkeypatch.setattr(dlf.time, "sleep", lambda s: None)
        monkeypatch.setattr(dlf, "_today", lambda: date(2027, 1, 15))   # 应披露报告期 2026-09-30
        return dlf.FundamentalDownloader()

    def test_empty_result_is_not_counted_as_skip(self, fake_baostock, fund_dir, monkeypatch, caplog):
        """请求成功但整个窗口内一行都没有：计入「空」并告警，不能混进「跳过」。"""
        fake_baostock._calls.empty_codes.add("sz.000001")
        with caplog.at_level(logging.INFO):
            self._fast(monkeypatch, fake_baostock).update_db(["profit"])
        msgs = [r.getMessage() for r in caplog.records]
        done = next(m for m in msgs if "完成" in m and "profit" in m)
        assert "新增=1" in done and "空=1" in done and "跳过=0" in done
        assert any("未取到任何数据" in m and "1 只" in m for m in msgs)

    def test_stale_after_update_fails_the_run(self, fake_baostock, fund_dir, monkeypatch, caplog):
        """更新后仍有类型未达到应披露报告期：输出达标比例并抛错，让季度脚本把该步记为失败。"""
        fake_baostock._calls.empty_codes.update({"sh.600000", "sz.000001"})
        with caplog.at_level(logging.WARNING):
            with pytest.raises(RuntimeError, match="profit") as exc:
                self._fast(monkeypatch, fake_baostock).update_db(["profit"])
        assert "profit 达标 0/0" in str(exc.value)               # 一只都没有：总数为 0，同样判为未达标
        assert "无数据" in str(exc.value)
        assert any("更新后仍未达标" in r.getMessage() for r in caplog.records)

    def test_stale_message_shows_coverage_and_latest(self, fake_baostock, fund_dir, monkeypatch):
        """复刻 11-10 的形态：本地有半年报、三季报取不到。报错里要写明达标比例和本地最新报告期。"""
        _write("600000", "profit", "2026-06-30")
        _write("000001", "profit", "2026-06-30")
        fake_baostock._calls.empty_codes.update({"sh.600000", "sz.000001"})
        with pytest.raises(RuntimeError) as exc:
            self._fast(monkeypatch, fake_baostock).update_db(["profit"])
        assert "profit 达标 0/2" in str(exc.value) and "2026-06-30" in str(exc.value)

    def test_all_types_attempted_before_failing(self, fake_baostock, fund_dir, monkeypatch):
        """第一类不达标不能中断后面的类型：五类都要先尝试完。"""
        fake_baostock._calls.empty_codes.update({"sh.600000", "sz.000001"})
        dl = self._fast(monkeypatch, fake_baostock)
        with pytest.raises(RuntimeError):
            dl.update_db()
        assert {fn for fn, *_ in fake_baostock._calls.query} == set(dlf.QUERY_FUNCS.values())

    def test_fresh_after_update_does_not_fail(self, fake_baostock, fund_dir, monkeypatch):
        self._fast(monkeypatch, fake_baostock).update_db(["profit", "balance"])
        res = sf.freshness(["profit", "balance"], as_of=date(2027, 1, 15))
        assert all(not r["stale"] for r in res.values())

    # ---- 会话中途失效（2026-12-20：利润类写入 2281 只后其余全部取空，重新登录后恢复）

    def test_incremental_skips_stocks_already_current(self, fake_baostock, fund_dir, monkeypatch):
        """增量更新只请求本地未达到应披露报告期的股票。"""
        _write("600000", "profit", "2026-09-30")
        self._fast(monkeypatch, fake_baostock).update_db(["profit"], incremental=True)
        queried = {code for _, code, _, _ in fake_baostock._calls.query}
        assert "sh.600000" not in queried and "sz.000001" in queried

    def test_dead_session_triggers_relogin_and_second_pass(self, fake_baostock, fund_dir, monkeypatch):
        """会话在第 1 只之后失效：连续取空触发重连，一轮结束后补抓，最终两只都取到。"""
        fake_baostock._calls.dead_after = 1                 # 每个会话只成功响应 1 次
        monkeypatch.setattr(dlf, "EMPTY_STREAK_RELOGIN", 1)
        self._fast(monkeypatch, fake_baostock).update_db(["profit"])
        assert fake_baostock._calls.login >= 2
        assert not sf.freshness(["profit"], as_of=date(2027, 1, 15))["profit"]["stale"]

    def test_still_empty_after_second_pass_is_reported(self, fake_baostock, fund_dir, monkeypatch, capsys):
        """重新登录也取不到（如限流）：补抓后仍为空，计入「空」并让更新失败。"""
        fake_baostock._calls.dead_after = 0
        fake_baostock._calls.revive = False
        monkeypatch.setattr(dlf, "EMPTY_STREAK_RELOGIN", 1)
        with pytest.raises(RuntimeError, match="fundamental/profit"):
            self._fast(monkeypatch, fake_baostock).update_db(["profit"])
        out = capsys.readouterr().out
        assert "空=2" in out and "重新登录" in out           # 告警同时输出到标准输出

    def test_incremental_full_pass_when_still_dead_keeps_old_data(self, fake_baostock, fund_dir, monkeypatch):
        """取不到数据时不能破坏本地已有的旧数据。"""
        _write("600000", "profit", "2026-06-30")
        fake_baostock._calls.dead_after = 0
        fake_baostock._calls.revive = False
        monkeypatch.setattr(dlf, "EMPTY_STREAK_RELOGIN", 1)
        with pytest.raises(RuntimeError):
            self._fast(monkeypatch, fake_baostock).update_db(["profit"], incremental=True)
        assert sf.last_date("600000", "profit") == "2026-06-30"
