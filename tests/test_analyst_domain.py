"""
tests/test_analyst_domain.py — 分析师预期域（docs/data.md 2.10）

覆盖：存储去重与读取、按交易日批量下载、
一致预期 EPS / 覆盖数 / 预期修正的 point-in-time 正确性。
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import data.store_analyst as store_an  # noqa: E402
from data import downloader_analyst as dla  # noqa: E402
from research import analyst as ra  # noqa: E402


def _row(code, date, org, quarter="2026Q4", eps=1.0, tp=10.0):
    return {"ts_code": f"{code}.SH", "name": "x", "report_date": date, "report_title": "t",
            "report_type": 1, "classify": None, "org_name": org, "author_name": None,
            "quarter": quarter, "op_rt": None, "op_pr": None, "tp": tp, "np": 1e5, "eps": eps,
            "pe": 10.0, "rd": None, "roe": 15.0, "ev_ebitda": None, "rating": "买入",
            "max_price": 11.0, "min_price": 9.0}


class TestStore:
    @pytest.fixture
    def world(self, tmp_path, monkeypatch):
        monkeypatch.setattr(store_an, "BASE_DIR", tmp_path)
        return tmp_path

    def test_save_load_roundtrip(self, world):
        df = pd.DataFrame([_row("600519", "20261210", "A"), _row("600519", "20261212", "B")])
        store_an.save(df)
        out = store_an.load()
        assert len(out) == 2
        assert list(out.columns[:4]) == ["code", "report_date", "org_name", "quarter"]
        assert out.loc[0, "code"] == "600519"
        assert store_an.last_date() == "2026-12-12"

    def test_dedup_same_report(self, world):
        df = pd.DataFrame([_row("600519", "20261210", "A", eps=1.0)])
        store_an.save(df)
        store_an.save(pd.DataFrame([_row("600519", "20261210", "A", eps=2.0)]))   # 同一份研报修正
        out = store_an.load()
        assert len(out) == 1
        assert out.loc[0, "eps"] == 2.0                                   # 同键以最新为准

    def test_different_org_or_quarter_kept(self, world):
        store_an.save(pd.DataFrame([_row("600519", "20261210", "A"),
                                    _row("600519", "20261210", "B"),
                                    _row("600519", "20261210", "A", quarter="2027Q4")]))
        assert len(store_an.load()) == 3

    def test_load_filters(self, world):
        store_an.save(pd.DataFrame([_row("600519", "20261210", "A"), _row("000001", "20261212", "B")]))
        assert len(store_an.load(codes=["600519"])) == 1
        assert len(store_an.load(start="2026-12-11")) == 1
        assert store_an.load(codes=["999999"]) is None

    def test_load_empty(self, world):
        assert store_an.load() is None
        assert store_an.last_date() is None


class _FakePro:
    def __init__(self, table):
        self.table = table
        self.calls = []

    def report_rc(self, **kw):
        self.calls.append(kw)
        d = self.table[self.table["report_date"] == kw["report_date"]]
        return d.reset_index(drop=True)


class TestDownloader:
    @pytest.fixture
    def world(self, tmp_path, monkeypatch):
        monkeypatch.setattr(store_an, "BASE_DIR", tmp_path)
        monkeypatch.setattr(dla.time, "sleep", lambda s: None)
        days = ["20261210", "20261211", "20261212", "20261215"]
        monkeypatch.setattr(dla, "_trading_days",
                            lambda start, end: [d for d in days if start <= d <= end])
        return days

    def test_init_by_date(self, world):
        table = pd.DataFrame([_row("600519", "20261210", "A"), _row("000001", "20261212", "B")])
        pro = _FakePro(table)
        res = dla.AnalystDownloader(pro).init_db("20261210", "20261215")
        assert len(pro.calls) == 4                                   # 每个交易日一次
        assert all("report_date" in c for c in pro.calls)
        assert res["days"] == 4 and res["rows"] == 2
        assert len(store_an.load()) == 2

    def test_init_respects_max_days(self, world):
        pro = _FakePro(pd.DataFrame([_row("600519", "20261210", "A")]))
        res = dla.AnalystDownloader(pro).init_db("20261210", "20261215", max_days=2)
        assert len(pro.calls) == 2 and res["days"] == 2

    def test_init_failure_counted_not_raised(self, world):
        class Broken(_FakePro):
            def report_rc(self, **kw):
                raise RuntimeError("rate limited")

        res = dla.AnalystDownloader(Broken(pd.DataFrame())).init_db("20261210", "20261211")
        assert res["failed"] == 2

    def test_update_falls_back_when_empty(self, world, monkeypatch):
        table = pd.DataFrame([_row("600519", "20261212", "A")])
        res = dla.AnalystDownloader(_FakePro(table)).update_db(days=2)
        assert res["days"] == 2                                      # 库为空 → 取最近 N 个交易日（12-12、12-15）
        assert len(store_an.load()) == 1

    def test_rate_limit_sleep_used(self, world, monkeypatch):
        slept = []
        monkeypatch.setattr(dla.time, "sleep", lambda s: slept.append(s))
        dla.AnalystDownloader(_FakePro(pd.DataFrame())).init_db("20261210", "20261211")
        assert slept and min(slept) >= 60                            # 接口限频 1 次/分钟


def _reports():
    """原始 Tushare 形态 → 经存储层整理成标准长表"""
    return store_an.normalize(pd.DataFrame([
        _row("600519", "20261201", "A", eps=1.0),
        _row("600519", "20261201", "B", eps=2.0),
        _row("600519", "20261210", "A", eps=3.0),     # A 修正：以最新一份为准
        _row("600519", "20261210", "C", eps=5.0),     # 新机构
        _row("600519", "20261201", "A", quarter="2027Q4", eps=9.0),   # 另一年度
        _row("000001", "20261205", "B", eps=0.5),
    ]))


class TestConsensus:
    def test_pit_latest_per_org_mean(self):
        df = _reports()
        dates = pd.to_datetime(["2026-12-05", "2026-12-09", "2026-12-11"])
        cons = ra.consensus_eps(df, dates, fy="2026Q4")
        # 12-05：只有 A、B 两份 → (1+2)/2
        assert cons.loc["2026-12-05", "600519"] == pytest.approx(1.5)
        # 12-09：仍是 1.5（A 的修正发布于 12-10，尚不可见）
        assert cons.loc["2026-12-09", "600519"] == pytest.approx(1.5)
        # 12-11：A=3（取最新一份）、B=2、C=5 → 10/3
        assert cons.loc["2026-12-11", "600519"] == pytest.approx(10 / 3)
        assert cons.loc["2026-12-05", "000001"] == pytest.approx(0.5)   # 发布当日即视为可见（口径见 docs/data.md 2.10）
        assert cons.loc["2026-12-09", "000001"] == pytest.approx(0.5)

    def test_fiscal_year_separation(self):
        df = _reports()
        dates = pd.to_datetime(["2026-12-11"])
        assert ra.consensus_eps(df, dates, fy="2027Q4").loc["2026-12-11", "600519"] == pytest.approx(9.0)
        assert np.isnan(ra.consensus_eps(df, dates, fy="2028Q4").loc["2026-12-11", "600519"])

    def test_coverage(self):
        df = _reports()
        cov = ra.coverage(df, pd.to_datetime(["2026-12-05", "2026-12-11"]), window_days=180)
        assert cov.loc["2026-12-05", "600519"] == 2
        assert cov.loc["2026-12-11", "600519"] == 3

    def test_revision(self):
        idx = pd.to_datetime(["2026-11-01", "2026-12-01"])
        cons = pd.DataFrame({"600519": [1.0, 1.2], "000001": [2.0, np.nan]}, index=idx)
        rev = ra.revision(cons, days=30)
        assert rev.loc["2026-12-01", "600519"] == pytest.approx(0.2)
        assert np.isnan(rev.loc["2026-11-01", "600519"])       # 无更早值
        assert np.isnan(rev.loc["2026-12-01", "000001"])       # 当前缺失

    def test_no_lookahead_truncation(self):
        df = _reports()
        full = ra.consensus_eps(df, pd.to_datetime(["2026-12-05", "2026-12-11"]), fy="2026Q4")
        cut = ra.consensus_eps(df[df["report_date"] <= "20261206"],
                               pd.to_datetime(["2026-12-05", "2026-12-11"]), fy="2026Q4")
        pd.testing.assert_series_equal(full.loc["2026-12-05"], cut.loc["2026-12-05"], check_names=False)
        assert np.isnan(cut.loc["2026-12-11", "600519"]) or cut.loc["2026-12-11", "600519"] == 1.5
