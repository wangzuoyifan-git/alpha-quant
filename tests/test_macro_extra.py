"""
tests/test_macro_extra.py — macro 域新增数据：信用利差 / LPR / SHIBOR（docs/data.md 2.5）
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import data.store_macro as store_macro  # noqa: E402
from data import downloader_macro as dlm  # noqa: E402


def _yield_raw():
    """模拟 ak.bond_china_yield 的返回：三条曲线 × 两个日期"""
    rows = []
    for d in ("2026-12-17", "2026-12-18"):
        for name, y3, y5 in (("中债国债收益率曲线", 1.05, 1.25),
                             ("中债中短期票据收益率曲线(AAA)", 1.45, 1.70),
                             ("中债商业银行普通债收益率曲线(AAA)", 1.30, 1.50)):
            rows.append({"曲线名称": name, "日期": pd.Timestamp(d).date(), "3月": 1.0, "6月": 1.01,
                         "1年": 1.02, "3年": y3, "5年": y5, "7年": 1.40, "10年": 1.50, "30年": 1.90})
    return pd.DataFrame(rows)


class TestStore:
    def test_new_types_registered(self):
        for t in ("credit_spread", "lpr", "shibor"):
            assert t in store_macro.VALID_TYPES


class TestCreditSpread:
    def test_build(self):
        out = dlm.build_credit_spread(_yield_raw())
        assert list(out.columns) == ["tsy_3y", "tsy_5y", "aaa_3y", "aaa_5y",
                                     "bank_aaa_3y", "bank_aaa_5y", "spread_aaa_3y", "spread_aaa_5y"]
        r = out.loc["2026-12-18"]
        assert r["spread_aaa_3y"] == pytest.approx(1.45 - 1.05)
        assert r["spread_aaa_5y"] == pytest.approx(1.70 - 1.25)
        assert r["bank_aaa_5y"] == pytest.approx(1.50)
        assert len(out) == 2

    def test_curve_missing_gives_nan_not_error(self):
        raw = _yield_raw()
        out = dlm.build_credit_spread(raw[raw["曲线名称"] != "中债中短期票据收益率曲线(AAA)"])
        assert np.isnan(out["spread_aaa_3y"]).all()
        assert out["tsy_5y"].notna().all()

    def test_empty_input(self):
        assert dlm.build_credit_spread(None) is None
        assert dlm.build_credit_spread(pd.DataFrame()) is None


class TestCreditYieldFetch:
    """ak.bond_china_yield 单次查询跨度超过约一年会「静默返回空表」（2026-12-20 实测：
    2018→2026 / 2025-07→2026-12 均为 0 行，按自然年分段正常）。抓取必须按年分段。"""

    @pytest.fixture
    def fake_ak(self, monkeypatch):
        import akshare
        calls = []

        def fake(start_date, end_date):
            calls.append((start_date, end_date))
            s, e = pd.Timestamp(start_date), pd.Timestamp(end_date)
            if (e - s).days > 366:          # 复刻真实接口的跨度限制
                return pd.DataFrame(columns=["曲线名称", "日期", "3年", "5年"])
            return pd.DataFrame({"曲线名称": ["中债国债收益率曲线"],
                                 "日期": [s.date()], "3年": [1.0], "5年": [1.2]})

        monkeypatch.setattr(akshare, "bond_china_yield", fake)
        return calls

    def test_fetch_chunks_by_year(self, fake_ak):
        out = dlm._fetch_credit_yield(start="20180101", end="20261220")
        assert out is not None and len(out) == 9            # 2018~2026 每年一行
        assert out["日期"].min() == pd.Timestamp("2018-01-01").date()
        assert out["日期"].max() == pd.Timestamp("2026-01-01").date()
        assert fake_ak[0] == ("20180101", "20181231")       # 首段从 start 起
        assert fake_ak[-1] == ("20260101", "20261220")      # 末段到 end 止
        assert all(pd.Timestamp(b) - pd.Timestamp(a) <= pd.Timedelta(days=366)
                   for a, b in fake_ak)                    # 每段跨度均不超限

    def test_fetch_default_end_is_today(self, fake_ak):
        dlm._fetch_credit_yield(start="20260101")
        assert fake_ak == [("20260101", dlm.datetime.now().strftime("%Y%m%d"))]

    def test_fetch_all_chunks_empty_returns_empty(self, monkeypatch):
        import akshare
        monkeypatch.setattr(akshare, "bond_china_yield",
                            lambda start_date, end_date: pd.DataFrame(columns=["曲线名称"]))
        out = dlm._fetch_credit_yield(start="20250101", end="20261220")
        assert out is not None and out.empty


class TestLprBuild:
    def test_pre_reform_rows_without_lpr_are_dropped(self):
        """来源把 1991 年起的贷款基准利率与 LPR 混在一起；两个 LPR 列全空的行不携带信息。"""
        raw = pd.DataFrame({"日期": ["1991-04-21", "2019-08-20", "2026-11-20"],
                            "1年期LPR": [np.nan, "4.25", "3.0"],
                            "5年期以上LPR": [np.nan, "4.85", "3.5"],
                            "短期贷款利率": ["8.64", "4.35", "4.35"],
                            "中长期贷款利率": ["9.72", "4.85", "4.9"]})
        out = dlm.build_lpr(raw)
        assert list(out.index.strftime("%Y-%m-%d")) == ["2019-08-20", "2026-11-20"]

    def test_row_with_only_one_tenor_is_kept(self):
        raw = pd.DataFrame({"日期": ["2015-01-01"], "1年期LPR": ["4.05"], "5年期以上LPR": [np.nan]})
        out = dlm.build_lpr(raw)
        assert len(out) == 1 and np.isnan(out["lpr_5y"].iloc[0])


class TestRates:
    def test_build_lpr(self):
        raw = pd.DataFrame({"日期": ["2026-10-20", "2026-11-20"], "1年期LPR": ["3.0", "3.0"],
                            "5年期以上LPR": ["3.5", "3.5"], "短期贷款利率": ["4.35", "4.35"]})
        out = dlm.build_lpr(raw)
        assert list(out.columns) == ["lpr_1y", "lpr_5y"]
        assert out.loc["2026-11-20", "lpr_5y"] == pytest.approx(3.5)
        assert len(out) == 2

    def test_build_shibor(self):
        raw = pd.DataFrame({"date": ["20261218", "20261217"], "on": [1.25, 1.24], "1w": [1.27, 1.26],
                            "1m": [1.36, 1.36], "3m": [1.38, 1.38], "6m": [1.40, 1.40],
                            "9m": [1.41, 1.41], "1y": [1.42, 1.42]})
        out = dlm.build_shibor(raw)
        assert "on" in out.columns and "1y" in out.columns
        assert out.index.max() == pd.Timestamp("2026-12-18")
        assert out.loc["2026-12-18", "on"] == pytest.approx(1.25)


class TestDownloader:
    @pytest.fixture
    def world(self, tmp_path, monkeypatch):
        monkeypatch.setattr(store_macro, "BASE_DIR", tmp_path)
        return tmp_path

    def test_saves_all_three(self, world, monkeypatch):
        monkeypatch.setattr(dlm, "_fetch_credit_yield", lambda: _yield_raw())
        monkeypatch.setattr(dlm, "_fetch_lpr", lambda: pd.DataFrame(
            {"日期": ["2026-11-20"], "1年期LPR": ["3.0"], "5年期以上LPR": ["3.5"]}))
        monkeypatch.setattr(dlm, "_fetch_shibor", lambda start: pd.DataFrame(
            {"date": ["20261218"], "on": [1.25], "1w": [1.27], "1m": [1.36], "3m": [1.38], "6m": [1.40],
             "9m": [1.41], "1y": [1.42]}))
        dlm.MacroDownloader()._download_cn_rates()
        dlm.MacroDownloader()._download_credit_spread()
        for t in ("credit_spread", "lpr", "shibor"):
            assert (world / f"{t}.parquet").exists(), t
        assert store_macro.load("credit_spread").loc["2026-12-18", "spread_aaa_5y"] == pytest.approx(0.45)

    def test_source_failure_does_not_raise(self, world, monkeypatch):
        def boom():
            raise RuntimeError("network down")

        monkeypatch.setattr(dlm, "_fetch_credit_yield", boom)
        monkeypatch.setattr(dlm, "_fetch_lpr", boom)
        monkeypatch.setattr(dlm, "_fetch_shibor", boom)
        dlm.MacroDownloader()._download_cn_rates()
        dlm.MacroDownloader()._download_credit_spread()
        assert not (world / "credit_spread.parquet").exists()

    def test_empty_source_is_logged_not_silently_skipped(self, world, monkeypatch, caplog):
        """「有接口、不报错、空表」是最危险的失败形态，必须留下日志。"""
        monkeypatch.setattr(dlm, "_fetch_credit_yield", lambda *a, **k: pd.DataFrame())
        monkeypatch.setattr(dlm, "_fetch_lpr", lambda: pd.DataFrame())
        monkeypatch.setattr(dlm, "_fetch_shibor", lambda start: pd.DataFrame())
        with caplog.at_level("WARNING"):
            dlm.MacroDownloader()._download_credit_spread()
            dlm.MacroDownloader()._download_cn_rates()
        msgs = " ".join(r.getMessage() for r in caplog.records)
        for t in ("credit_spread", "lpr", "shibor"):
            assert t in msgs and "空" in msgs, t
        assert not (world / "credit_spread.parquet").exists()

    def test_full_refetch_replaces_stale_rows(self, world, monkeypatch):
        """三类均为全量重取，必须整表覆盖：来源删除/修正了某行时本地库要能纠正。
        2026-12-20 实测教训：LPR 剔除 1991~2013 的空行后，因用 save（追加）旧行仍留在磁盘上。"""
        stale = pd.DataFrame({"lpr_1y": [np.nan] * 10, "lpr_5y": [np.nan] * 10},
                             index=pd.date_range("1991-04-21", periods=10, name="date"))
        store_macro.replace("lpr", stale)
        monkeypatch.setattr(dlm, "_fetch_shibor", lambda start: pd.DataFrame(
            {"date": ["20261218"], "on": [1.25]}))
        monkeypatch.setattr(dlm, "_fetch_lpr", lambda: pd.DataFrame(
            {"日期": ["2026-11-20"], "1年期LPR": ["3.0"], "5年期以上LPR": ["3.5"]}))
        dlm.MacroDownloader()._download_cn_rates()
        out = store_macro.load("lpr")
        assert list(out.index.strftime("%Y-%m-%d")) == ["2026-11-20"]    # 全空旧行被清除

    def test_replace_refuses_truncated_refetch(self, world, monkeypatch, caplog):
        """来源部分分段静默返回空表时，不能用残缺历史覆盖完整历史。
        判据是「非空单元格数」而不是行数：剔除全空行不损失信息，应允许覆盖。"""
        idx = pd.date_range("2020-01-01", periods=100, name="date")
        store_macro.replace("credit_spread", pd.DataFrame({"tsy_5y": 1.0}, index=idx))
        monkeypatch.setattr(dlm, "_fetch_credit_yield", lambda *a, **k: _yield_raw())  # 仅 2 行且有值
        with caplog.at_level("WARNING"):
            dlm.MacroDownloader()._download_credit_spread()
        out = store_macro.load("credit_spread")
        assert len(out) == 100 and out.index.min() == idx[0]       # 旧表原样保留
        assert "拒绝覆盖" in " ".join(r.getMessage() for r in caplog.records)

    def test_first_download_has_nothing_to_protect(self, world, monkeypatch):
        monkeypatch.setattr(dlm, "_fetch_credit_yield", lambda *a, **k: _yield_raw())
        dlm.MacroDownloader()._download_credit_spread()
        assert len(store_macro.load("credit_spread")) == 2

    def test_hooked_into_init_and_update(self, world, monkeypatch):
        calls = []
        monkeypatch.setattr(dlm.MacroDownloader, "_download_cn_rates", lambda self: calls.append("rates"))
        monkeypatch.setattr(dlm.MacroDownloader, "_download_credit_spread", lambda self: calls.append("credit"))
        monkeypatch.setattr(dlm.MacroDownloader, "_print_stats", lambda self: None)
        for name in ("_download_bond_yield", "_download_m2", "_download_cpi_ppi", "_download_pmi",
                     "_download_shrongji", "_download_cny_usd", "_download_overseas"):
            monkeypatch.setattr(dlm.MacroDownloader, name, lambda self, **kw: None)
        d = dlm.MacroDownloader()
        d.init_db()
        d.update_db()
        assert calls.count("rates") == 2 and calls.count("credit") == 2
