"""tests/test_price_chain.py — 停牌残留行清理与复权断链检测（2026-12-22）

规则见 docs/data.md 2.1：
- A 股个股文件不得保留 trade_status="0" 的停牌占位行；停牌日整行缺失。
- 后复权序列满足 (close/prev_close-1)*100 ≈ pct_chg（容差 0.5pp）；否则为复权断链。
- 单日涨跌幅异常按板块分档：主板 10%、创业板/科创板 20%、北交所 30%、主板 ST 5%。
"""
from __future__ import annotations

import pandas as pd
import pytest

from data import quality as q
from data import downloader_tushare as dt
from tools import clean_price_chain as cpc


def _mk(rows, statuses=None, is_st=None):
    n = len(next(iter(rows.values())))
    idx = pd.date_range("2025-01-02", periods=n, freq="B", name="date")
    df = pd.DataFrame(rows, index=idx)
    df["trade_status"] = statuses or ["1"] * n
    df["is_st"] = is_st or ["0"] * n
    return df


class TestSuspensionRows:
    def test_find_suspension_rows(self):
        df = _mk({"close": [10.0, 10.0, 11.0]}, statuses=["1", "0", "1"])
        rem = q.find_suspension_rows(df)
        assert list(rem.index) == [df.index[1]]
        assert len(q.find_suspension_rows(_mk({"close": [10.0, 11.0]}))) == 0

    def test_drop_suspension_rows(self):
        df = _mk({"close": [10.0, 5.0, 11.0], "pct_chg": [None, None, 10.0]},
                 statuses=["1", "0", "1"])
        cleaned, removed = q.drop_suspension_rows(df)
        assert len(cleaned) == 2 and len(removed) == 1
        assert cleaned["trade_status"].eq("1").all()
        assert list(cleaned["close"]) == [10.0, 11.0]
        # 不修改入参、保留原列
        assert len(df) == 3 and "pct_chg" in removed.columns


class TestBrokenChain:
    def test_normal_chain_ok(self):
        df = _mk({"close": [10.0, 11.0, 12.1], "pct_chg": [None, 10.0, 10.0]})
        assert len(q.find_broken_chain(df)) == 0

    def test_detects_ratio_mismatch(self):
        df = _mk({"close": [10.0, 9.0, 9.9], "pct_chg": [None, 10.0, 10.0]})
        broken = q.find_broken_chain(df)
        assert len(broken) == 1
        assert broken.index[0] == df.index[1]
        assert broken["calc_ret"].iloc[0] == pytest.approx(-10.0)
        assert broken["dev"].iloc[0] == pytest.approx(20.0, abs=1e-6)
        for col in ("prev_close", "close", "calc_ret", "pct_chg", "dev"):
            assert col in broken.columns

    def test_suspension_rows_are_skipped(self):
        """残留行（status=0）不参与链式比较：前后保留行 10→11 是连续的"""
        df = _mk({"close": [10.0, 5.0, 11.0], "pct_chg": [None, None, 10.0]},
                 statuses=["1", "0", "1"])
        assert len(q.find_broken_chain(df)) == 0

    def test_tolerance(self):
        ok = _mk({"close": [10.0, 11.04], "pct_chg": [None, 10.0]})    # 0.4pp
        bad = _mk({"close": [10.0, 11.06], "pct_chg": [None, 10.0]})    # 0.6pp
        assert len(q.find_broken_chain(ok)) == 0
        assert len(q.find_broken_chain(bad)) == 1

    def test_first_row_and_nan_pct_ignored(self):
        df = _mk({"close": [10.0, 11.0], "pct_chg": [None, None]})
        assert len(q.find_broken_chain(df)) == 0


class TestPriceLimit:
    def test_limit_tiers(self):
        assert q.price_limit_pct("600519") == 10.0
        assert q.price_limit_pct("300750") == 20.0
        assert q.price_limit_pct("688256") == 20.0
        assert q.price_limit_pct("920010") == 30.0
        assert q.price_limit_pct("830799") == 30.0
        assert q.price_limit_pct("000001", is_st=True) == 5.0
        assert q.price_limit_pct("300750", is_st=True) == 20.0   # 创业板 ST 仍是 20%

    def _one(self, code, pct, is_st="0"):
        df = _mk({"close": [10.0, 10.0 * (1 + pct / 100)], "pct_chg": [None, pct]},
                 is_st=["0", is_st])
        return q.check_price_anomaly(df, code)

    def test_main_board(self):
        assert self._one("600519", 10.4) == []          # 涨停 10% + 容差内
        res = self._one("600519", 11.5)
        assert len(res) == 1 and res[0]["limit"] == 10.0

    def test_growth_board_20pct_not_flagged(self):
        assert self._one("300750", 15.0) == []          # 旧 ±11% 会误报
        res = self._one("688256", 22.0)
        assert len(res) == 1 and res[0]["limit"] == 20.0

    def test_bj_30pct(self):
        assert self._one("920010", 25.0) == []
        res = self._one("920010", 32.0)
        assert len(res) == 1 and res[0]["limit"] == 30.0

    def test_st_5pct(self):
        res = self._one("000001", 7.0, is_st="1")
        assert len(res) == 1 and res[0]["limit"] == 5.0

    def test_halted_row_skipped(self):
        df = _mk({"close": [10.0, 13.0], "pct_chg": [None, 30.0]}, statuses=["1", "0"])
        assert q.check_price_anomaly(df, "600519") == []


class TestCleanTool:
    def _make_dir(self, tmp_path):
        stock = tmp_path / "stock"
        stock.mkdir()
        a = _mk({"close": [10.0, 10.0, 11.0], "pct_chg": [None, None, 10.0]},
                statuses=["1", "0", "1"])
        a.to_parquet(stock / "600001.parquet")
        b = _mk({"close": [20.0, 22.0], "pct_chg": [None, 10.0]})
        b.to_parquet(stock / "600002.parquet")
        return stock

    def test_dry_run_is_read_only(self, tmp_path):
        stock = self._make_dir(tmp_path)
        out = tmp_path / "out"
        res = cpc.clean_dir(stock, out, apply=False)
        assert res["residue_rows"] == 1 and res["affected_files"] == 1
        assert not out.exists()
        assert len(pd.read_parquet(stock / "600001.parquet")) == 3

    def test_apply_exports_backups_and_drops(self, tmp_path):
        stock = self._make_dir(tmp_path)
        out = tmp_path / "out"
        res = cpc.clean_dir(stock, out, apply=True)
        assert res["applied"] is True and res["residue_rows"] == 1
        df = pd.read_parquet(stock / "600001.parquet")
        assert len(df) == 2 and not df["trade_status"].eq("0").any()
        assert list(df["close"]) == [10.0, 11.0]
        removed = pd.read_csv(out / "suspension_rows.csv", encoding="utf-8-sig",
                              dtype={"code": str})
        assert len(removed) == 1 and removed["code"].iloc[0] == "600001"
        assert (out / "backup" / "600001.parquet").exists()
        assert len(pd.read_parquet(stock / "600002.parquet")) == 2   # 未受影响文件不动
        # 幂等
        res2 = cpc.clean_dir(stock, out, apply=True)
        assert res2["residue_rows"] == 0 and res2["affected_files"] == 0

    def test_reports_broken_chain(self, tmp_path):
        stock = tmp_path / "stock"
        stock.mkdir()
        bad = _mk({"close": [10.0, 9.0, 9.9], "pct_chg": [None, 10.0, 10.0]})
        bad.to_parquet(stock / "600003.parquet")
        res = cpc.clean_dir(stock, tmp_path / "out", apply=False)
        assert res["broken_rows"] == 1 and res["broken_stocks"] == 1
        assert "600003" in res["broken_codes"]


class TestRefetchFull:
    def _dl(self, monkeypatch, frames):
        dl = object.__new__(dt.TushareKlineDownloader)
        dl._settled_end = lambda end: "2026-12-21"
        calls = []

        def fake_stock(tscode, code, sd, ed):
            calls.append((tscode, sd, ed))
            return frames.get(code)

        replaced = []
        monkeypatch.setattr(dt, "_to_ts_date", lambda d: d.replace("-", ""))
        monkeypatch.setattr(dl, "_download_stock", fake_stock)
        monkeypatch.setattr(dt.store, "replace",
                            lambda code, df, **kw: replaced.append((code, df, kw)))
        monkeypatch.setattr(dt.time, "sleep", lambda s: None)
        monkeypatch.setattr(dt, "_log", lambda *a, **k: None)
        return dl, calls, replaced

    def test_ok_and_fail_counts(self, monkeypatch):
        good = pd.DataFrame({"date": pd.to_datetime(["2026-12-21"]), "close": [11.0]})
        dl, calls, replaced = self._dl(monkeypatch, {"600001": good, "600002": None})
        res = dl.refetch_full(["600001", "600002"], start="2024-01-02")
        assert res["ok"] == 1 and res["fail"] == 1 and res["failed"] == ["600002"]
        assert calls[0] == ("600001.SH", "20240102", "20261221")
        assert calls[1] == ("600002.SH", "20240102", "20261221")
        assert len(replaced) == 1
        assert replaced[0][0] == "600001"
        assert replaced[0][2] == {"asset_type": "stock", "market": "cn"}

    def test_preserves_existing_is_st(self, monkeypatch):
        good = pd.DataFrame({"date": pd.to_datetime(["2025-01-02", "2026-12-21"]),
                             "close": [10.0, 11.0], "is_st": ["0", "0"]})
        dl, calls, replaced = self._dl(monkeypatch, {"600001": good})
        old = pd.DataFrame({"is_st": ["1"]}, index=pd.to_datetime(["2025-01-02"]))
        monkeypatch.setattr(dt.store, "load", lambda *a, **k: old)
        res = dl.refetch_full(["600001"], start="2024-01-02")
        assert res["ok"] == 1
        out = replaced[0][1].set_index("date")
        assert out.loc["2025-01-02", "is_st"] == "1"
        assert out.loc["2026-12-21", "is_st"] == "0"
