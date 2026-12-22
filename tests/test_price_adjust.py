"""
tests/test_price_adjust.py — 复权口径统一与执行层原始价换算（2026-12-22）

覆盖：
- 后复权字段与原始价反算（A 股/ETF 乘法、港股加法）
- 信号转原始价（price / exit_levels / key_levels / analysis 区间）
- 港股后复权对齐（除权日非交易日也要前向填充）与切片后 preclose/pct_chg 完整
- 港股不再回落不复权 Tushare；repair_hk_adj 保留估值列
- 每日预检工具 tools.price_chain_precheck（只读、只告警、返回 0）
"""
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import data.store as store
import data.downloader_hk as dhk
from strategies.base import ExitLevels, ScaleLevel, Signal


@pytest.fixture
def temp_market_dir(tmp_path, monkeypatch):
    original = store.BASE_DIR
    store.BASE_DIR = tmp_path / "market"
    store.BASE_DIR.mkdir(parents=True, exist_ok=True)
    store.IPO_FILE = store.BASE_DIR / "ipo_dates.json"
    for market, atypes in store.MARKET_ASSET_TYPES.items():
        for atype in atypes:
            (store.BASE_DIR / market / atype).mkdir(parents=True, exist_ok=True)
    yield store.BASE_DIR
    store.BASE_DIR = original
    store.IPO_FILE = original / "ipo_dates.json"


# ═══════════════════════════════════════════════════════════════
# 1. 字段与原始价反算
# ═══════════════════════════════════════════════════════════════

class TestRawPrice:

    def _save_stock(self):
        idx = pd.to_datetime(["2026-01-05", "2026-01-06"])
        store.replace("600001", pd.DataFrame({
            "close": [10.0, 22.0], "adj_factor": [1.0, 2.0],
        }, index=idx), asset_type="stock", market="cn")

    def test_columns_declared(self):
        assert "adj_factor" in store.COLUMNS["cn"]["stock"]
        assert "adj_factor" in store.COLUMNS["hk"]["stock"]
        assert "adj_cash" in store.COLUMNS["hk"]["stock"]

    def test_cn_stock_raw_price(self, temp_market_dir):
        from data.price_adjust import raw_scale, to_raw_price
        self._save_stock()
        assert raw_scale("600001") == pytest.approx(0.5)       # raw = 22 / 2 = 11
        assert to_raw_price("600001", 22.0) == pytest.approx(11.0)
        assert raw_scale("600001", date="2026-01-05") == pytest.approx(1.0)
        assert to_raw_price("600001", 10.0, date="2026-01-05") == pytest.approx(10.0)

    def test_cn_etf_raw_price(self, temp_market_dir):
        from data.price_adjust import raw_scale
        idx = pd.to_datetime(["2026-01-05"])
        store.replace("159516", pd.DataFrame({"close": [3.0], "adj_factor": [3.0]}, index=idx),
                      asset_type="etf", market="cn")
        assert raw_scale("159516", asset_type="etf") == pytest.approx(1.0 / 3.0)

    def test_hk_stock_raw_price_additive(self, temp_market_dir):
        """港股：hfq = raw * factor + cash → raw = (hfq - cash) / factor。"""
        from data.price_adjust import raw_scale, to_raw_price
        idx = pd.to_datetime(["2026-01-05"])
        store.replace("00700", pd.DataFrame({
            "close": [2025.93], "adj_factor": [5.0], "adj_cash": [278.93],
        }, index=idx), asset_type="stock", market="hk")
        assert raw_scale("00700", market="hk") == pytest.approx(349.4 / 2025.93)
        assert to_raw_price("00700", 2025.93, market="hk") == pytest.approx(349.4)

    def test_missing_factor_and_code_fallback_to_one(self, temp_market_dir):
        from data.price_adjust import raw_scale
        idx = pd.to_datetime(["2026-01-05"])
        store.replace("600002", pd.DataFrame({"close": [10.0]}, index=idx),
                      asset_type="stock", market="cn")
        assert raw_scale("600002") == pytest.approx(1.0)
        assert raw_scale("999999") == pytest.approx(1.0)

    def test_index_never_adjusted(self, temp_market_dir):
        from data.price_adjust import raw_scale
        idx = pd.to_datetime(["2026-01-05"])
        store.replace("000300", pd.DataFrame({"close": [4000.0]}, index=idx),
                      asset_type="index", market="cn")
        assert raw_scale("000300", asset_type="index") == pytest.approx(1.0)


# ═══════════════════════════════════════════════════════════════
# 2. 信号转原始价
# ═══════════════════════════════════════════════════════════════

class TestSignalToRaw:

    def _signal(self):
        return Signal(
            code="600001", name="测试", signal="BUY", price=22.0, reason="r", score=80.0,
            extra={
                "pct_chg": 2.0,
                "key_levels": [{"price": 20.0, "action": "buy"}],
                "exit_levels": {
                    "stop_loss": 18.0, "take_profit": 26.0, "atr": 2.0,
                    "support": 16.0, "resistance": 24.0,
                    "scale_levels": [{"price": 19.0, "level_type": "soft_stop",
                                      "action": "reduce", "size_pct": -0.5,
                                      "reason": "", "cancels_group": ""}],
                },
                "analysis": {"price_low_20d": 14.0, "price_high_20d": 30.0,
                             "turnover": 3.5, "available": True},
            },
        )

    def test_convert_scales_all_price_fields(self, temp_market_dir):
        from data.price_adjust import convert_signals_to_raw
        idx = pd.to_datetime(["2026-01-06"])
        store.replace("600001", pd.DataFrame({"close": [22.0], "adj_factor": [2.0]}, index=idx))
        sig = self._signal()
        out = convert_signals_to_raw([sig])
        assert out[0] is sig
        assert sig.price == pytest.approx(11.0)
        el = sig.extra["exit_levels"]
        assert el["stop_loss"] == pytest.approx(9.0)
        assert el["take_profit"] == pytest.approx(13.0)
        assert el["atr"] == pytest.approx(1.0)
        assert el["support"] == pytest.approx(8.0)
        assert el["resistance"] == pytest.approx(12.0)
        assert el["scale_levels"][0]["price"] == pytest.approx(9.5)
        assert sig.extra["key_levels"][0]["price"] == pytest.approx(10.0)
        a = sig.extra["analysis"]
        assert a["price_low_20d"] == pytest.approx(7.0)
        assert a["price_high_20d"] == pytest.approx(15.0)
        assert a["turnover"] == pytest.approx(3.5)      # 非价格字段不动

    def test_scale_exit_levels_object(self):
        from data.price_adjust import scale_exit_levels
        el = ExitLevels(stop_loss=18.0, take_profit=26.0, atr=2.0, support=16.0,
                        resistance=24.0, scale_levels=[
                            ScaleLevel(price=19.0, level_type="soft_stop",
                                       action="reduce", size_pct=-0.5, reason="x")])
        out = scale_exit_levels(el, 0.5)
        assert out.stop_loss == pytest.approx(9.0)
        assert out.take_profit == pytest.approx(13.0)
        assert out.atr == pytest.approx(1.0)
        assert out.support == pytest.approx(8.0)
        assert out.resistance == pytest.approx(12.0)
        assert out.scale_levels[0].price == pytest.approx(9.5)
        assert el.stop_loss == 18.0                    # 原对象不变


# ═══════════════════════════════════════════════════════════════
# 3. 港股后复权
# ═══════════════════════════════════════════════════════════════

class TestHkHfq:

    def _raw(self):
        return pd.DataFrame({
            "date": pd.to_datetime(["2026-01-02", "2026-01-05", "2026-01-06"]),
            "open": [10.0, 5.0, 5.0], "high": [10.5, 5.2, 5.3],
            "low": [9.5, 4.8, 4.9], "close": [10.0, 5.0, 5.2],
            "volume": [100, 200, 300], "amount": [1000, 1000, 1500],
        })

    def _factors(self):
        # 除权日 2026-01-04 是非交易日（周日）：必须前向填充到 01-05
        return pd.DataFrame({
            "date": pd.to_datetime(["2026-01-04"]),
            "hfq_factor": ["2"], "cash": ["1"],
        })

    def test_additive_formula_and_nontrading_exdate(self):
        out = dhk._apply_hfq_adjust(self._raw(), self._factors())
        assert out["close"].tolist() == pytest.approx([10.0, 11.0, 11.4])
        assert out["open"].tolist() == pytest.approx([10.0, 11.0, 11.0])
        assert out["adj_factor"].tolist() == pytest.approx([1.0, 2.0, 2.0])
        assert out["adj_cash"].tolist() == pytest.approx([0.0, 1.0, 1.0])
        assert out["volume"].tolist() == [100, 200, 300]      # 量额不复权
        # 原始价可反算
        assert (out["close"] - out["adj_cash"]).div(out["adj_factor"]).tolist() == pytest.approx([10.0, 5.0, 5.2])

    def test_factor_table_missing_means_no_adjust(self):
        out = dhk._apply_hfq_adjust(self._raw(), pd.DataFrame(columns=["date", "hfq_factor", "cash"]))
        assert out["close"].tolist() == pytest.approx([10.0, 5.0, 5.2])
        assert out["adj_factor"].tolist() == pytest.approx([1.0, 1.0, 1.0])
        assert out["adj_cash"].tolist() == pytest.approx([0.0, 0.0, 0.0])

    def test_slice_keeps_preclose_and_pct_chg(self, monkeypatch):
        """增量只取单日时，preclose/pct_chg 必须来自全历史序列，不能为 NaN。"""
        raw = self._raw()
        fac = self._factors()

        def fake_sina(code, adjust):
            if adjust == "hfq-factor":
                return fac.copy()
            return raw.copy()

        monkeypatch.setattr(dhk, "_sina_hk", fake_sina)
        dl = dhk.HKDownloader.__new__(dhk.HKDownloader)
        out = dl._download_stock_ak("00700", "2026-01-05", "2026-01-06")
        assert len(out) == 2
        assert out["preclose"].iloc[0] == pytest.approx(10.0)
        assert out["pct_chg"].iloc[0] == pytest.approx(10.0)       # 11.0 / 10.0 - 1
        assert out["close"].iloc[0] == pytest.approx(11.0)
        assert "adj_factor" in out.columns and "adj_cash" in out.columns

    def test_download_one_does_not_fall_back_to_unadjusted(self, monkeypatch):
        dl = dhk.HKDownloader.__new__(dhk.HKDownloader)
        dl._pro = object()           # Tushare 可用也不回落（hk_daily_adj 无权限）
        monkeypatch.setattr(dl, "_download_stock_ak", lambda c, s, e: None)
        assert dl._download_one("00700", "2026-01-05", "2026-01-06") == "fail"

    def test_repair_hk_adj_keeps_valuation(self, temp_market_dir, monkeypatch):
        idx = pd.to_datetime(["2026-01-02"])
        store.replace("00700", pd.DataFrame({
            "close": [349.4], "adj_factor": [1.0], "adj_cash": [0.0],
            "pe_ttm": [11.2], "pb_mrq": [2.2], "pcf_ttm": [9.3],
        }, index=idx), asset_type="stock", market="hk")

        new = pd.DataFrame({
            "date": pd.to_datetime(["2026-01-02", "2026-01-05"]),
            "open": [2000.0, 2010.0], "high": [2000.0, 2010.0],
            "low": [2000.0, 2010.0], "close": [2000.0, 2020.0],
            "preclose": [float("nan"), 2000.0], "volume": [1, 1],
            "amount": [1.0, 1.0], "pct_chg": [float("nan"), 1.0],
            "adj_factor": [5.0, 5.0], "adj_cash": [278.93, 278.93],
        })
        dl = dhk.HKDownloader.__new__(dhk.HKDownloader)
        monkeypatch.setattr(dl, "_download_stock_ak",
                            lambda c, s, e: new.copy())
        monkeypatch.setattr(dhk.time, "sleep", lambda *_: None)
        res = dl.repair_hk_adj(codes=["00700"], sleep=0)
        assert res["ok"] == 1 and res["fail"] == 0
        out = store.load("00700", asset_type="stock", market="hk")
        assert out["close"].iloc[-1] == pytest.approx(2020.0)
        assert out.loc[idx[0], "pe_ttm"] == pytest.approx(11.2)
        assert out.loc[idx[0], "pb_mrq"] == pytest.approx(2.2)
        assert out.loc[idx[0], "pcf_ttm"] == pytest.approx(9.3)
        assert "adj_factor" in out.columns and "adj_cash" in out.columns


# ═══════════════════════════════════════════════════════════════
# 4. 每日预检工具（只读、只告警）
# ═══════════════════════════════════════════════════════════════

class TestPriceChainPrecheck:

    def _mk(self, rows, statuses=None):
        n = len(rows)
        idx = pd.date_range("2026-01-02", periods=n, freq="B", name="date")
        df = pd.DataFrame(rows, index=idx)
        df["trade_status"] = statuses or ["1"] * n
        df["is_st"] = "0"
        return df

    def test_scan_dir_counts_and_readonly(self, tmp_path):
        from tools import price_chain_precheck as pcp
        d = tmp_path / "stock"
        d.mkdir()
        good = self._mk({"close": [10.0, 11.0], "pct_chg": [float("nan"), 10.0]})
        broken = self._mk({"close": [10.0, 9.0], "pct_chg": [float("nan"), 10.0]})
        jump = self._mk({"close": [10.0, 11.6], "pct_chg": [float("nan"), 16.0]})
        good.to_parquet(d / "600001.parquet")
        broken.to_parquet(d / "600002.parquet")
        jump.to_parquet(d / "600003.parquet")
        before = {p.name: p.read_bytes() for p in d.iterdir()}

        res = pcp.scan_dir(d, code_type="cn_stock")
        assert res["files"] == 3
        assert res["broken_rows"] == 1 and res["broken_codes"] == ["600002"]
        jump_anoms = [a for a in res["limit_anomalies"] if a["code"] == "600003"]
        assert len(jump_anoms) == 1 and jump_anoms[0]["date"] == "2026-01-05"
        assert {p.name: p.read_bytes() for p in d.iterdir()} == before   # 不修改文件

    def test_main_always_returns_zero_on_anomalies(self, tmp_path, monkeypatch, capsys):
        from tools import price_chain_precheck as pcp
        root = tmp_path / "market"
        for sub in ("cn/stock", "cn/etf", "hk/stock"):
            (root / sub).mkdir(parents=True)
        broken = self._mk({"close": [10.0, 9.0], "pct_chg": [float("nan"), 10.0]})
        broken.to_parquet(root / "cn" / "stock" / "600002.parquet")
        broken.to_parquet(root / "cn" / "etf" / "159516.parquet")
        broken.to_parquet(root / "hk" / "stock" / "00700.parquet")

        rc = pcp.main(["--root", str(root)])
        out = capsys.readouterr().out
        assert rc == 0
        assert "复权断链" in out and "只告警" in out


# ═══════════════════════════════════════════════════════════════
# 5. A 股 adj_factor 挂载
# ═══════════════════════════════════════════════════════════════

class TestStockAdjFactorAttach:

    def test_attach_by_date(self, monkeypatch):
        import data.downloader_tushare as dlt
        dl = dlt.TushareKlineDownloader.__new__(dlt.TushareKlineDownloader)
        dl._pro = None
        monkeypatch.setattr(dl, "_adj_series",
                            lambda day: pd.Series({"600001.SH": 2.0, "600002.SH": 3.0}))
        df = pd.DataFrame({
            "date": pd.to_datetime(["2026-01-05", "2026-01-06"]),
            "close": [20.0, 21.0],
        })
        out = dl._attach_adj_factor(df.copy(), "600001.SH")
        assert out["adj_factor"].tolist() == pytest.approx([2.0, 2.0])
