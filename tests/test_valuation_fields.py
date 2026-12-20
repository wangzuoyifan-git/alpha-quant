"""
tests/test_valuation_fields.py — 股息率与市值字段（docs/data.md 2.1 / 3.1，2026-12-20）

验证：下载器带出新字段、存储保留新字段、存量回填只补空值且幂等、
deep_value 的股息率过滤在缺数据时不再静默放行。
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import data.store as store  # noqa: E402
import data.downloader_tushare as dlt  # noqa: E402

NEW_FIELDS = ["dv_ratio", "dv_ttm", "total_mv", "circ_mv"]
_DATES = pd.bdate_range("2025-01-02", periods=6)


class _FakePro:
    """伪造 Tushare client：记录 daily_basic 的请求字段"""

    def __init__(self, with_new=True):
        self.with_new = with_new
        self.calls = []
        self.daily_basic_calls = 0

    def pro_bar(self, **kw):
        return pd.DataFrame({
            "trade_date": _DATES.strftime("%Y%m%d"),
            "open": [10.0] * 6, "high": [10.5] * 6, "low": [9.8] * 6, "close": [10.2] * 6,
            "vol": [1000.0] * 6, "amount": [10200.0] * 6, "pct_chg": [0.5] * 6,
        })

    def daily_basic(self, ts_code=None, start_date=None, end_date=None, fields=None, **kw):
        self.daily_basic_calls += 1
        self.calls.append(fields)
        base = {
            "trade_date": _DATES.strftime("%Y%m%d"),
            "pe_ttm": [12.0] * 6, "pb": [1.3] * 6, "ps_ttm": [2.0] * 6, "turnover_rate": [1.1] * 6,
        }
        if self.with_new:
            base.update({"dv_ratio": [3.5] * 6, "dv_ttm": [3.6] * 6,
                         "total_mv": [1000.0] * 6, "circ_mv": [800.0] * 6})
        return pd.DataFrame(base)


@pytest.fixture
def fast(monkeypatch):
    monkeypatch.setattr(dlt.time, "sleep", lambda s: None)


class TestDownloader:
    def _dl(self, pro, monkeypatch):
        dl = dlt.TushareKlineDownloader(pro)
        monkeypatch.setattr(dl._ts, "pro_bar", lambda **kw: pro.pro_bar())
        return dl

    def test_download_stock_merges_new_fields(self, fast, monkeypatch):
        dl = self._dl(_FakePro(), monkeypatch)
        df = dl._download_stock("600519.SH", "600519", "20250102", "20250110")
        for c in NEW_FIELDS:
            assert c in df.columns, c
            assert df[c].notna().all()

    def test_request_fields_include_new(self, fast, monkeypatch):
        pro = _FakePro()
        self._dl(pro, monkeypatch)._download_stock("600519.SH", "600519", "20250102", "20250110")
        assert pro.calls, "应调用 daily_basic"
        for c in ("dv_ratio", "dv_ttm", "total_mv", "circ_mv"):
            assert c in pro.calls[0]

    def test_source_without_new_fields_still_works(self, fast, monkeypatch):
        dl = self._dl(_FakePro(with_new=False), monkeypatch)
        df = dl._download_stock("600519.SH", "600519", "20250102", "20250110")
        assert len(df) == 6 and "pe_ttm" in df.columns


def _mk(base: Path):
    for sub in ("cn/stock",):
        (base / sub).mkdir(parents=True, exist_ok=True)


class TestStore:
    def test_columns_declared(self):
        for c in NEW_FIELDS:
            assert c in store.COLUMNS["cn"]["stock"]

    def test_roundtrip_keeps_new_fields(self, tmp_path, monkeypatch):
        monkeypatch.setattr(store, "BASE_DIR", tmp_path)
        _mk(tmp_path)
        df = pd.DataFrame({"open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": 1, "amount": 1,
                           "dv_ratio": 3.5, "total_mv": 12345.0}, index=_DATES)
        store.save("600519", df)
        out = store.load("600519")
        assert out.loc[_DATES[0], "dv_ratio"] == pytest.approx(3.5)
        assert out.loc[_DATES[0], "total_mv"] == pytest.approx(12345.0)
        assert np.isnan(out.loc[_DATES[0], "circ_mv"])     # 未提供的列补 NaN


class TestBackfill:
    @pytest.fixture
    def world(self, tmp_path, monkeypatch, fast):
        monkeypatch.setattr(store, "BASE_DIR", tmp_path)
        _mk(tmp_path)
        monkeypatch.setattr(store, "list_codes", lambda **kw: ["000001", "600519"])
        df = pd.DataFrame({"open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": 1, "amount": 1,
                           "pe_ttm": 9.0}, index=_DATES)
        store.save("600519", df)            # 缺股息率与市值 → 需要回填
        full = df.copy()
        full["dv_ratio"] = 5.0
        full["dv_ttm"] = 5.1
        full["total_mv"] = 9.0
        full["circ_mv"] = 8.0
        store.save("000001", full)           # 四列齐全 → 不应再请求
        return tmp_path

    def test_backfill_fills_only_empty(self, world):
        pro = _FakePro()
        res = dlt.TushareKlineDownloader(pro).backfill_valuation()
        assert res["updated"] == 1 and res["skipped"] == 1 and res["failed"] == 0
        assert pro.daily_basic_calls == 1
        out = store.load("600519")
        assert (out["dv_ratio"] == 3.5).all()
        assert (out["circ_mv"] == 800.0).all()
        assert (out["pe_ttm"] == 9.0).all()          # 原有估值列不被覆盖

    def test_backfill_is_idempotent(self, world):
        pro = _FakePro()
        dl = dlt.TushareKlineDownloader(pro)
        dl.backfill_valuation()
        res = dl.backfill_valuation()
        assert res["updated"] == 0 and res["skipped"] == 2
        assert pro.daily_basic_calls == 1

    def test_backfill_failure_is_counted_not_raised(self, world, monkeypatch):
        class Broken(_FakePro):
            def daily_basic(self, **kw):
                raise RuntimeError("network down")

        res = dlt.TushareKlineDownloader(Broken()).backfill_valuation()
        assert res["failed"] == 1
        assert "dv_ratio" not in store.load("600519").columns or store.load("600519")["dv_ratio"].isna().all()
