"""
tests/test_panel.py — 研究面板契约单元测试（research/README.md「面板契约」）

用合成 Parquet 构造 2 只股票 + 1 只北交所股票，验证：
自动截止日、缓存失效、字段可配置、缓存不依赖 pickle、北交所排除、停牌日处理。
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import research.panel as panel  # noqa: E402

COLS = ["open", "high", "low", "close", "volume", "amount", "is_st", "pe_ttm", "pb_mrq", "pct_chg", "turn"]


def _frame(closes, amounts=None):
    """closes: list of close（None 表示当日停牌——与真实数据一致，停牌日**整行缺失**）"""
    idx = pd.bdate_range("2026-12-01", periods=len(closes))
    amount = amounts if amounts is not None else [1e8] * len(closes)
    rows = [
        {"open": c, "high": c, "low": c, "close": c, "volume": 1e6, "amount": a,
         "is_st": 0, "pe_ttm": 10.0, "pb_mrq": 1.5, "pct_chg": 0.0, "turn": 1.2}
        for c, a in zip(closes, amount) if c is not None
    ]
    idx_keep = [d for c, d in zip(closes, idx) if c is not None]
    return pd.DataFrame(rows, index=pd.DatetimeIndex(idx_keep))[COLS]


@pytest.fixture
def world(tmp_path, monkeypatch):
    """构造临时数据域：600519 / 000001 正常，830799 北交所应被排除"""
    base = tmp_path / "market"
    cache = tmp_path / "cache"
    cache.mkdir()
    for sub in ("cn/stock", "meta"):
        (base / sub).mkdir(parents=True)

    d1 = _frame([10.0, 10.5, None, 11.0], amounts=[1e8, 1e8, None, 1e8])   # 第 3 日停牌
    d2 = _frame([20.0, 20.5, 21.0, None], amounts=[2e8, 2e8, 2e8, None])   # 第 4 日停牌
    dbj = _frame([5.0, 5.0, 5.0, 5.0])
    d1.to_parquet(base / "cn/stock/600519.parquet")
    d2.to_parquet(base / "cn/stock/000001.parquet")
    dbj.to_parquet(base / "cn/stock/830799.parquet")

    cal = pd.DataFrame({"is_trading": [1]}, index=pd.DatetimeIndex(["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"]))
    cal.to_parquet(base / "meta/calendar.parquet")

    monkeypatch.setattr(panel, "BASE_DIR", base)
    monkeypatch.setattr(panel, "CACHE_DIR", cache)
    return {"base": base, "cache": cache, "last": "2026-12-04"}


def _advance(world):
    """数据推进到 12-07（下一个工作日）"""
    for code, close in (("600519", 11.5), ("000001", 21.5)):
        p = world["base"] / f"cn/stock/{code}.parquet"
        df = pd.read_parquet(p)
        row = _frame([close]).iloc[0]
        row.name = pd.Timestamp("2026-12-07")
        pd.concat([df, row.to_frame().T]).to_parquet(p)
    cal = pd.read_parquet(world["base"] / "meta/calendar.parquet")
    cal.loc[pd.Timestamp("2026-12-07")] = 1
    cal.sort_index().to_parquet(world["base"] / "meta/calendar.parquet")


class TestEndResolution:
    def test_default_end_is_latest_local_date(self, world):
        p = panel.load_panel(use_cache=False)
        assert p.dates[-1] == pd.Timestamp("2026-12-04")
        assert len(p.dates) == 4

    def test_explicit_end_truncates(self, world):
        p = panel.load_panel(end="2026-12-02", use_cache=False)
        assert p.dates[-1] == pd.Timestamp("2026-12-02")

    def test_bj_excluded(self, world):
        p = panel.load_panel(use_cache=False)
        assert "830799" not in p.codes
        assert sorted(p.codes) == ["000001", "600519"]


class TestCache:
    def test_cache_invalidates_when_data_advances(self, world):
        p1 = panel.load_panel()
        assert p1.dates[-1] == pd.Timestamp("2026-12-04")
        _advance(world)
        p2 = panel.load_panel()
        assert p2.dates[-1] == pd.Timestamp("2026-12-07")   # 旧实现会一直返回 12-04

    def test_second_call_hits_cache(self, world, monkeypatch):
        panel.load_panel()
        calls = {"n": 0}
        real = pd.read_parquet

        def counting(path, *a, **kw):
            # 只统计行情文件；交易日历是判断「数据是否推进」的依据，每次都会读一次（很小）
            if "cn" + str(Path("/")) in str(path) and "meta" not in str(path):
                calls["n"] += 1
            return real(path, *a, **kw)

        monkeypatch.setattr(panel.pd, "read_parquet", counting)
        panel.load_panel()
        assert calls["n"] == 0, "第二次加载应命中缓存，不再读行情 Parquet"

    def test_auto_cache_does_not_accumulate(self, world):
        panel.load_panel()
        _advance(world)
        panel.load_panel()
        files = list(world["cache"].glob("research_panel_stock_*.npz"))
        assert len(files) == 1, f"自动缓存应替换而非累积: {[f.name for f in files]}"
        assert files[0].name.endswith("2026-12-07.npz")

    def test_explicit_end_cache_is_kept(self, world):
        panel.load_panel(end="2026-12-02")
        _advance(world)
        panel.load_panel()   # 自动模式重建
        assert (world["cache"] / "research_panel_stock_2024-01-02_2026-12-02.npz").exists()

    def test_cache_loadable_without_pickle(self, world):
        panel.load_panel()
        f = next(world["cache"].glob("research_panel_stock_*.npz"))
        z = np.load(f, allow_pickle=False)
        assert list(z["codes"]) == ["000001", "600519"]
        assert not z["codes"].dtype.hasobject


class TestPriceBasisGuard:
    """缓存 meta 记录复权口径标记：口径变更 / 旧缓存无标记时自动失效重建（2026-12-22）。"""

    def _meta(self, world):
        f = next(world["cache"].glob("research_panel_stock_*.npz"))
        z = np.load(f, allow_pickle=False)
        return json.loads(str(z["meta"]))

    def test_default_price_basis_is_hfq(self):
        assert panel.PRICE_BASIS.startswith("hfq")

    def test_cache_meta_records_price_basis(self, world):
        panel.load_panel()
        assert self._meta(world).get("adj") == panel.PRICE_BASIS

    def _rewrite_meta(self, world, **updates):
        f = next(world["cache"].glob("research_panel_stock_*.npz"))
        z = np.load(f, allow_pickle=False)
        meta = json.loads(str(z["meta"]))
        meta.update(updates)
        arrays = {k: z[k] for k in z.files if k != "meta"}
        np.savez_compressed(f, meta=np.array(json.dumps(meta)), **arrays)

    def _count_parquet_reads(self, world, monkeypatch):
        calls = {"n": 0}
        real = pd.read_parquet

        def counting(path, *a, **kw):
            if "cn" + str(Path("/")) in str(path) and "meta" not in str(path):
                calls["n"] += 1
            return real(path, *a, **kw)

        monkeypatch.setattr(panel.pd, "read_parquet", counting)
        return calls

    def test_old_cache_without_price_basis_rebuilds(self, world, monkeypatch):
        """升级前的缓存（meta 无 adj 字段）必须失效重建，不能沿用旧口径价格。"""
        panel.load_panel()
        f = next(world["cache"].glob("research_panel_stock_*.npz"))
        z = np.load(f, allow_pickle=False)
        meta = json.loads(str(z["meta"]))
        meta.pop("adj", None)
        arrays = {k: z[k] for k in z.files if k != "meta"}
        np.savez_compressed(f, meta=np.array(json.dumps(meta)), **arrays)

        calls = self._count_parquet_reads(world, monkeypatch)
        p = panel.load_panel()
        assert calls["n"] > 0, "旧缓存应被判定失效并重建"
        assert self._meta(world).get("adj") == panel.PRICE_BASIS
        assert p["close"].loc["2026-12-01", "600519"] == pytest.approx(10.0)

    def test_stale_price_basis_rebuilds(self, world, monkeypatch):
        """复权口径标记不一致（如旧前复权口径）时同样失效重建。"""
        panel.load_panel()
        self._rewrite_meta(world, adj="qfq:v0")
        calls = self._count_parquet_reads(world, monkeypatch)
        panel.load_panel()
        assert calls["n"] > 0
        assert self._meta(world).get("adj") == panel.PRICE_BASIS


class TestFields:
    def test_default_fields_include_turn(self, world):
        p = panel.load_panel(use_cache=False)
        assert "turn" in p.data
        assert p["turn"].loc["2026-12-01", "600519"] == pytest.approx(1.2)

    def test_field_missing_in_kline_is_nan(self, world):
        p = panel.load_panel(use_cache=False)
        assert p["ps_ttm"].isna().all().all()

    def test_custom_field_subset(self, world):
        p = panel.load_panel(fields=("close", "amount"), use_cache=False)
        assert set(p.data) == {"close", "amount"}

    def test_cache_missing_requested_field_rebuilds(self, world):
        panel.load_panel(fields=("close",))
        p = panel.load_panel(fields=("close", "turn"))
        assert p["turn"].loc["2026-12-01", "600519"] == pytest.approx(1.2)

    def test_etf_asset_type_uses_own_cache(self, world):
        (world["base"] / "cn/etf").mkdir()
        _frame([1.0, 1.0, 1.0, 1.0]).to_parquet(world["base"] / "cn/etf/510300.parquet")
        p = panel.load_panel(asset_type="etf")
        assert p.codes == ["510300"]
        assert any("etf" in f.name for f in world["cache"].glob("research_panel_*.npz"))


class TestSuspensionHandling:
    def test_suspended_day(self, world):
        p = panel.load_panel(use_cache=False)
        assert p["close"].loc["2026-12-03", "600519"] == pytest.approx(10.5)   # 向前填充
        assert p["amount"].loc["2026-12-03", "600519"] == 0                      # 置 0
        assert p["turn"].loc["2026-12-03", "600519"] != p["turn"].loc["2026-12-03", "600519"]  # NaN：不填 0
        assert np.isnan(p["pct_chg"].loc["2026-12-03", "600519"])                # pct_chg 保持不填充

    def test_turn_missing_on_trading_day_stays_nan(self, world):
        """正常交易但换手率字段缺失：必须保持 NaN，不得当成零换手（实测 603690 有此情况）"""
        p = world["base"] / "cn/stock/600519.parquet"
        df = pd.read_parquet(p)
        assert df.loc["2026-12-01", "amount"] == 1e8                # 当日有成交
        df.loc["2026-12-01", "turn"] = np.nan                       # 但换手率缺失
        df.to_parquet(p)
        out = panel.load_panel(use_cache=False)
        assert np.isnan(out["turn"].loc["2026-12-01", "600519"])
        assert out["turn"].loc["2026-12-02", "600519"] == pytest.approx(1.2)


class TestLatestTradingDate:
    def test_calendar_capped_by_today(self, world, monkeypatch):
        cal = pd.read_parquet(world["base"] / "meta/calendar.parquet")
        cal.loc[pd.Timestamp("2099-01-01")] = 1
        cal.to_parquet(world["base"] / "meta/calendar.parquet")
        assert panel.latest_trading_date() == "2026-12-04"

    def test_fallback_without_calendar(self, world):
        (world["base"] / "meta/calendar.parquet").unlink()
        assert panel.latest_trading_date() == "2026-12-04"

    def test_none_when_no_data(self, world):
        for p in (world["base"] / "cn/stock").glob("*.parquet"):
            p.unlink()
        (world["base"] / "meta/calendar.parquet").unlink()
        assert panel.latest_trading_date() is None
