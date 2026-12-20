"""
tests/test_finstmt.py — 财务原始科目域（docs/data.md 2.11）

覆盖：存储与版本去重、时点正确读取（更正公告不得泄露到过去）、
单季化 / 资本开支率 / 自由现金流、下载器限速与断点续跑。
"""
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import data.store_finstmt as store_fs  # noqa: E402
import data.downloader_finstmt as dlf  # noqa: E402
import research.finstmt as rf  # noqa: E402


def _rows(*specs):
    """specs: (end_date, ann_date, update_flag, revenue, np)"""
    return pd.DataFrame(
        [{"end_date": pd.Timestamp(e), "ann_date": pd.Timestamp(a), "update_flag": f,
          "total_revenue": rev, "n_income_attr_p": np_} for e, a, f, rev, np_ in specs]
    ).set_index("end_date")


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr(store_fs, "BASE_DIR", tmp_path)
    return tmp_path


class TestStore:
    def test_invalid_type_rejected(self, world):
        with pytest.raises(ValueError):
            store_fs.save("600519", _rows(("2025-03-31", "2025-04-29", 0, 1, 1)), "balance")

    def test_versions_coexist_and_dedup(self, world):
        df = _rows(("2025-06-30", "2025-08-15", 0, 100, 10),
                   ("2025-06-30", "2025-09-20", 1, 100, 12))     # 更正公告
        store_fs.save("600519", df, "income")
        store_fs.save("600519", _rows(("2025-06-30", "2025-08-15", 0, 100, 10)), "income")  # 重复写入
        raw = pd.read_parquet(world / "income" / "600519.parquet")
        assert len(raw) == 2                                 # 两个版本都保留，重复行不增加
        assert store_fs.exists("600519", "income")
        assert store_fs.list_codes("income") == ["600519"]

    def test_load_default_returns_latest_version(self, world):
        store_fs.save("600519", _rows(("2025-03-31", "2025-04-29", 0, 50, 5),
                                      ("2025-06-30", "2025-08-15", 0, 100, 10),
                                      ("2025-06-30", "2025-09-20", 1, 100, 12)), "income")
        out = store_fs.load("600519", "income")
        assert list(out.index.strftime("%Y-%m-%d")) == ["2025-03-31", "2025-06-30"]
        assert out.loc["2025-06-30", "n_income_attr_p"] == 12    # 取更正后
        assert store_fs.last_date("600519", "income") == "2025-06-30"

    def test_load_missing_returns_none(self, world):
        assert store_fs.load("000001", "income") is None
        assert store_fs.last_date("000001", "income") is None

    def test_load_asof_does_not_leak_restatement(self, world):
        """更正公告发布前，读到的必须是更正前的数。"""
        store_fs.save("600519", _rows(("2025-06-30", "2025-08-15", 0, 100, 10),
                                      ("2025-06-30", "2025-09-20", 1, 100, 12)), "income")
        before = store_fs.load("600519", "income", as_of="2025-08-31")
        on_day = store_fs.load("600519", "income", as_of="2025-09-20")
        after = store_fs.load("600519", "income", as_of="2025-10-01")
        assert before.loc["2025-06-30", "n_income_attr_p"] == 10
        assert on_day.loc["2025-06-30", "n_income_attr_p"] == 12     # 公告当日可见
        assert after.loc["2025-06-30", "n_income_attr_p"] == 12

    def test_load_asof_hides_unreported_period(self, world):
        store_fs.save("600519", _rows(("2025-03-31", "2025-04-29", 0, 50, 5),
                                      ("2025-06-30", "2025-08-15", 0, 100, 10)), "income")
        out = store_fs.load("600519", "income", as_of="2025-06-30")
        assert list(out.index.strftime("%Y-%m-%d")) == ["2025-03-31"]  # 半年报尚未公告

    def test_load_asof_tie_prefers_adjusted_and_skips_unknown_date(self, world):
        store_fs.save("600519", _rows(("2025-06-30", "2025-08-15", 0, 100, 10),
                                      ("2025-06-30", "2025-08-15", 1, 100, 11),
                                      ("2025-09-30", None, 0, 150, 15)), "income")
        out = store_fs.load("600519", "income", as_of="2025-08-31")
        assert list(out.index.strftime("%Y-%m-%d")) == ["2025-06-30"]
        assert out.loc["2025-06-30", "n_income_attr_p"] == 11         # 同日取调整后
        assert store_fs.load("600519", "income")["n_income_attr_p"].iloc[-1] == 15  # 最新视图保留未知日期行


class TestDerived:
    def test_single_quarter(self):
        ytd = pd.Series([10, 25, 45, 60, 15], index=pd.to_datetime(
            ["2025-03-31", "2025-06-30", "2025-09-30", "2025-12-31", "2026-03-31"]))
        q = rf.single_quarter(ytd)
        assert q.tolist()[:4] == [10, 15, 20, 15]
        assert q.loc["2026-03-31"] == 15                                 # 一季度不与上年四季度相减
        assert q.loc["2025-03-31"] == 10

    def test_single_quarter_missing_prior_is_nan(self):
        ytd = pd.Series([25, 45], index=pd.to_datetime(["2025-06-30", "2025-09-30"]))
        q = rf.single_quarter(ytd)
        assert np.isnan(q.loc["2025-06-30"]) and q.loc["2025-09-30"] == 20

    def test_single_quarter_does_not_borrow_across_gaps_in_year(self):
        ytd = pd.Series([10, 60], index=pd.to_datetime(["2025-03-31", "2025-12-31"]))
        assert np.isnan(rf.single_quarter(ytd).loc["2025-12-31"])      # 缺 Q3 累计，不能硬减 Q1

    def test_ratios(self):
        df = pd.DataFrame({"total_revenue": [100.0, 240.0], "c_pay_acq_const_fiolta": [10.0, 30.0],
                           "n_cashflow_act": [20.0, 50.0]})
        assert rf.capex_to_revenue(df).tolist() == pytest.approx([0.10, 0.125])
        assert rf.free_cashflow(df).tolist() == pytest.approx([10.0, 20.0])
        assert np.isnan(rf.capex_to_revenue(pd.DataFrame(
            {"total_revenue": [0.0], "c_pay_acq_const_fiolta": [5.0]})).iloc[0])   # 零营收不除

    def test_single_quarter_revenue_respects_pit(self, world):
        """用 as_of 读取后的累计值做单季化：更正前后的单季数应不同。"""
        store_fs.save("600519", _rows(("2025-06-30", "2025-08-15", 0, 100, 10),
                                      ("2025-09-30", "2025-10-28", 0, 150, 15),
                                      ("2025-09-30", "2025-12-01", 1, 180, 20)), "income")
        q_before = rf.single_quarter(store_fs.load("600519", "income", as_of="2025-11-15")["total_revenue"])
        q_after = rf.single_quarter(store_fs.load("600519", "income", as_of="2025-12-02")["total_revenue"])
        assert q_before.loc["2025-09-30"] == 50 and q_after.loc["2025-09-30"] == 80


class _FakePro:
    """模拟 Tushare pro：逐只股票调用，按类型返回固定列；disclosure_date 返回披露日历。"""

    def __init__(self, fail_codes=(), disclose=None, no_calendar=False):
        self.calls = []
        self.fail_codes = set(fail_codes)
        self.no_calendar = no_calendar
        # disclose: {6位代码: {报告期: 实际披露日}}；默认三只股票各期均已披露
        base = {"20261231": None, "20260930": "20261030", "20260630": "20260829",
                "20260331": "20260428", "20251231": "20260327"}
        self.disclose = {c: dict(base, **(disclose or {}).get(c, {}))
                         for c in ["600519", "000001", "300750"]}

    def disclosure_date(self, end_date):
        if self.no_calendar:
            raise Exception("抱歉，您没有访问该接口的权限")
        if any(end_date not in d for d in self.disclose.values()):
            return pd.DataFrame(columns=["ts_code", "ann_date", "end_date", "pre_date", "actual_date"])
        self.calls.append(("disclosure_date", end_date))
        return pd.DataFrame({
            "ts_code": [f"{c}.SZ" for c in self.disclose],
            "ann_date": end_date, "end_date": end_date,
            "pre_date": [d[end_date] or "" for d in self.disclose.values()],
            "actual_date": [d[end_date] or "" for d in self.disclose.values()]})

    def __getattr__(self, name):
        def _call(ts_code, start_date="", end_date="", fields=""):
            self.calls.append((name, ts_code))
            if ts_code[:6] in self.fail_codes:
                raise RuntimeError("抱歉，您每分钟最多访问该接口N次")
            end = "20260930"
            return pd.DataFrame({
                "ts_code": [ts_code, ts_code], "end_date": [end, "20260630"],
                "ann_date": ["20261030", "20260829"], "f_ann_date": ["20261030", "20260829"],
                "update_flag": ["1", "1"], "total_revenue": [100.0, 60.0], "revenue": [100.0, 60.0],
                "n_income_attr_p": [10.0, 6.0], "operate_profit": [12.0, 7.0],
                "n_cashflow_act": [15.0, 9.0], "c_pay_acq_const_fiolta": [4.0, 2.0],
                "free_cashflow": [11.0, 7.0], "q_netprofit_yoy": [5.0, 4.0], "q_sales_yoy": [3.0, 2.0],
                "ebitda": [14.0, 8.0], "roe_waa": [8.0, 5.0], "netprofit_margin": [10.0, 10.0]})
        return _call


class TestDownloader:
    def test_fetches_three_types_per_code(self, world):
        res = dlf.FinstmtDownloader(_FakePro(), pause=0, batch=1000).update_db(
            codes=["600519", "000001"], start="20210101")
        assert res == {"updated": 2, "skipped": 0, "failed": 0}
        for t in ("income", "cashflow", "fina"):
            assert store_fs.exists("600519", t) and store_fs.exists("000001", t)
        assert sorted(store_fs.list_codes("income")) == ["000001", "600519"]
        inc = store_fs.load("600519", "income")
        assert list(inc.index.strftime("%Y-%m-%d")) == ["2026-06-30", "2026-09-30"]
        assert inc.loc["2026-09-30", "total_revenue"] == 100
        assert inc["update_flag"].iloc[0] == 1                           # 字符串转为整数

    def test_ts_code_suffix_follows_exchange(self, world):
        pro = _FakePro()
        dlf.FinstmtDownloader(pro, pause=0, batch=1000).update_db(
            codes=["600519", "000001", "300750", "688256", "920008"], start="20210101")
        suffixes = {c.split(".")[1] for name, c in pro.calls if name != "disclosure_date"}
        assert suffixes == {"SH", "SZ", "BJ"}
        assert ("income", "688256.SH") in pro.calls
        assert ("income", "920008.BJ") in pro.calls

    def test_resumable_skips_codes_already_disclosed_locally(self, world, monkeypatch):
        monkeypatch.setattr(dlf, "_today", lambda: date(2026, 12, 20))
        dlf.FinstmtDownloader(_FakePro(), pause=0, batch=1000).update_db(codes=["600519"], start="20210101")
        pro = _FakePro()
        res = dlf.FinstmtDownloader(pro, pause=0, batch=1000).update_db(codes=["600519", "000001"], start="20210101")
        assert res == {"updated": 1, "skipped": 1, "failed": 0}
        assert all(c != "600519.SH" for name, c in pro.calls)           # 已到目标期的股票不再调用

    def test_not_yet_disclosed_stock_is_skipped(self, world, monkeypatch):
        """披露窗口内：已披露的要抓，预约披露日还没到的股票本地已最新则跳过。"""
        monkeypatch.setattr(dlf, "_today", lambda: date(2026, 11, 5))
        pro = _FakePro(disclose={"000001": {"20260930": "20261120"}})
        store_fs.save("000001", _rows(("20260630", "20260829", 1, 1, 1)), "income")
        store_fs.save("000001", _rows(("20260630", "20260829", 1, 1, 1)), "cashflow")
        store_fs.save("000001", _rows(("20260630", "20260829", 1, 1, 1)), "fina")
        store_fs.save_fetch_meta({"done": {"000001": "20210101"}})     # 历史已按该起始期抓过
        res = dlf.FinstmtDownloader(pro, pause=0, batch=1000).update_db(codes=["600519", "000001"], start="20210101")
        assert res == {"updated": 1, "skipped": 1, "failed": 0}
        assert all(c != "000001.SZ" for name, c in pro.calls)

    def test_falls_back_to_45_day_rule_without_calendar(self, world, monkeypatch):
        monkeypatch.setattr(dlf, "_today", lambda: date(2026, 12, 20))
        for t in ("income", "cashflow", "fina"):
            store_fs.save("600519", _rows(("20260930", "20261030", 1, 1, 1)), t)
        store_fs.save_fetch_meta({"done": {"600519": "20210101"}})
        res = dlf.FinstmtDownloader(_FakePro(no_calendar=True), pause=0, batch=1000).update_db(
            codes=["600519", "000001"], start="20210101")
        assert res == {"updated": 1, "skipped": 1, "failed": 0}

    def test_stock_without_fetch_record_is_refetched(self, world, monkeypatch):
        """存量数据没有"按哪个起始期抓过"的记录：即使最新期已到位也重抓一次，以确认历史覆盖。"""
        monkeypatch.setattr(dlf, "_today", lambda: date(2026, 12, 20))
        for t in ("income", "cashflow", "fina"):
            store_fs.save("600519", _rows(("20260930", "20261030", 1, 1, 1)), t)
        pro = _FakePro()
        res = dlf.FinstmtDownloader(pro, pause=0, batch=1000).update_db(codes=["600519"], start="20150101")
        assert res == {"updated": 1, "skipped": 0, "failed": 0}
        assert store_fs.fetch_meta()["done"] == {"600519": "20150101"}

    def test_incomplete_stock_is_refetched(self, world, monkeypatch):
        """三张表只要有一张缺失或落后，就要重取，不能因为其中一张齐全就跳过。"""
        monkeypatch.setattr(dlf, "_today", lambda: date(2026, 12, 20))
        store_fs.save("600519", _rows(("20260930", "20261030", 1, 1, 1)), "income")
        res = dlf.FinstmtDownloader(_FakePro(), pause=0, batch=1000).update_db(codes=["600519"], start="20210101")
        assert res["updated"] == 1 and store_fs.exists("600519", "fina")

    def test_pacing_sleeps_between_batches(self, world, monkeypatch):
        sleeps = []
        monkeypatch.setattr(dlf.time, "sleep", lambda s: sleeps.append(s))
        dlf.FinstmtDownloader(_FakePro(), pause=0.25, batch=2).update_db(
            codes=["600519", "000001", "300750"], start="20210101")
        n_calls = 9                                                     # 3 只 × 3 张表
        assert sleeps == [0.25] * (n_calls // 2)                        # 每满一批停一次

    def test_rate_limit_error_counts_as_failed_not_raised(self, world, monkeypatch):
        monkeypatch.setattr(dlf.time, "sleep", lambda s: None)
        res = dlf.FinstmtDownloader(_FakePro(fail_codes={"000001"}), pause=0, batch=1000).update_db(
            codes=["600519", "000001"], start="20210101")
        assert res == {"updated": 1, "skipped": 0, "failed": 1}
        assert not store_fs.exists("000001", "income")

    def test_fallback_period_rule(self):
        """兜底规则：季末满 45 天才视为多数公司已披露。"""
        assert dlf.fallback_period(date(2026, 12, 20)) == "20260930"
        assert dlf.fallback_period(date(2026, 11, 14)) == "20260930"
        assert dlf.fallback_period(date(2026, 11, 13)) == "20260630"
        assert dlf.fallback_period(date(2026, 8, 10)) == "20260331"       # 半年报季末未满 45 天
        assert dlf.fallback_period(date(2026, 4, 10)) == "20251231"

    # ---- 历史起始期与断点记录 ----
    @staticmethod
    def _stock_calls(pro):
        return [c for _, c in pro.calls if c.endswith(".SH") or c.endswith(".SZ")]

    def test_earlier_start_refetches_even_when_latest(self, world):
        """把历史往前扩时，已到最新报告期的股票也必须重抓，否则历史永远停在旧起始期。"""
        dlf.FinstmtDownloader(_FakePro(), pause=0, batch=1000).update_db(codes=["600519"], start="20210101")
        pro = _FakePro()
        res = dlf.FinstmtDownloader(pro, pause=0, batch=1000).update_db(codes=["600519"], start="20150101")
        assert res == {"updated": 1, "skipped": 0, "failed": 0}
        assert "600519.SH" in self._stock_calls(pro)

    def test_later_start_keeps_earlier_coverage(self, world):
        """已按更早的起始期抓过的股票，用更晚的起始期调用时仍跳过，记录不被覆盖。"""
        dlf.FinstmtDownloader(_FakePro(), pause=0, batch=1000).update_db(codes=["600519"], start="20150101")
        pro = _FakePro()
        res = dlf.FinstmtDownloader(pro, pause=0, batch=1000).update_db(codes=["600519"], start="20210101")
        assert res == {"updated": 0, "skipped": 1, "failed": 0}
        assert self._stock_calls(pro) == []
        assert store_fs.fetch_meta()["done"]["600519"] == "20150101"     # 记录不被更晚的起始期覆盖

    def test_interrupted_refetch_resumes_without_repeating_done_codes(self, world):
        dlf.FinstmtDownloader(_FakePro(), pause=0, batch=1000).update_db(
            codes=["600519", "000001"], start="20210101")
        res = dlf.FinstmtDownloader(_FakePro(fail_codes={"000001"}), pause=0, batch=1000).update_db(
            codes=["600519", "000001"], start="20150101")
        assert res == {"updated": 1, "skipped": 0, "failed": 1}          # 中断在第二只
        pro = _FakePro()
        res = dlf.FinstmtDownloader(pro, pause=0, batch=1000).update_db(
            codes=["600519", "000001"], start="20150101")
        assert res == {"updated": 1, "skipped": 1, "failed": 0}
        assert "600519.SH" not in self._stock_calls(pro)                 # 已按新起始期抓过的不再重复

    def test_failed_stock_is_not_recorded_as_done(self, world):
        res = dlf.FinstmtDownloader(_FakePro(fail_codes={"600519"}), pause=0, batch=1000).update_db(
            codes=["600519"], start="20150101")
        assert res["failed"] == 1 and "600519" not in store_fs.fetch_meta()["done"]
    def test_default_start_is_2015(self):
        assert dlf.DEFAULT_START == "20150101"


class TestCli:
    def test_update_finstmt_command(self, world, monkeypatch, capsys):
        import tushare as ts
        import main
        seen = {}

        class Fake:
            def __init__(self, pro, **kw):
                seen["pro"] = pro

            def update_db(self, codes=None, start="20210101"):
                seen.update(codes=codes, start=start)
                return {"updated": 2, "skipped": 1, "failed": 0}

        monkeypatch.setattr(dlf, "FinstmtDownloader", Fake)
        monkeypatch.setattr(ts, "pro_api", lambda token, timeout=20: "PRO")
        monkeypatch.setitem(main.DATA_SOURCE, "tushare_token", "tok")
        main.cmd_update_finstmt(codes=["600519", "000001"], start="2021-01-01")
        assert seen == {"pro": "PRO", "codes": ["600519", "000001"], "start": "20210101"}
        out = capsys.readouterr().out
        assert "更新 2" in out and "跳过 1" in out and "失败 0" in out

    def test_update_finstmt_without_token(self, world, monkeypatch, capsys):
        import main
        monkeypatch.setitem(main.DATA_SOURCE, "tushare_token", "")
        main.cmd_update_finstmt()
        assert "TUSHARE_TOKEN" in capsys.readouterr().out

    def test_update_finstmt_default_start_is_2015(self, world, monkeypatch, capsys):
        import tushare as ts
        import main
        seen = {}

        class Fake:
            def __init__(self, pro, **kw):
                pass

            def update_db(self, codes=None, start=""):
                seen["start"] = start
                return {"updated": 0, "skipped": 0, "failed": 0}

        monkeypatch.setattr(dlf, "FinstmtDownloader", Fake)
        monkeypatch.setattr(ts, "pro_api", lambda token, timeout=20: "PRO")
        monkeypatch.setitem(main.DATA_SOURCE, "tushare_token", "tok")
        main.cmd_update_finstmt(codes=["600519"])                        # 不传 start，走默认值
        assert seen["start"] == "20150101"
