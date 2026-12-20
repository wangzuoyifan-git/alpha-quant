"""
test_store_factor.py — factor 域存储层单元测试（重构后：计算型因子）
原资金流测试已迁往 test_store_moneyflow.py
"""
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import data.store_factor as sfact


@pytest.fixture
def tmp_factor_dir(tmp_path, monkeypatch):
    original = sfact.BASE_DIR
    sfact.BASE_DIR = tmp_path / "factor"
    sfact.BASE_DIR.mkdir(parents=True, exist_ok=True)
    yield sfact.BASE_DIR
    sfact.BASE_DIR = original


class TestFactorRoundtrip:
    def test_single_file_save_load(self, tmp_factor_dir):
        dates = pd.date_range("2024-01-02", "2024-03-29", freq="B")
        df = pd.DataFrame({"date": dates, "value": 1.0})
        sfact.save("momentum", df)
        loaded = sfact.load("momentum")
        assert loaded is not None
        assert len(loaded) == len(dates)
        assert isinstance(loaded.index, pd.DatetimeIndex)

    def test_per_code_save_load(self, tmp_factor_dir):
        dates = pd.date_range("2024-01-02", "2024-03-29", freq="B")
        df = pd.DataFrame({"date": dates, "value": 1.0})
        sfact.save("quality", df, code="600519")
        loaded = sfact.load("quality", code="600519")
        assert loaded is not None
        assert len(loaded) == len(dates)

    def test_dedup(self, tmp_factor_dir):
        dates1 = pd.date_range("2024-01-02", "2024-01-20", freq="B")
        dates2 = pd.date_range("2024-01-15", "2024-01-31", freq="B")
        df1 = pd.DataFrame({"date": dates1, "value": 1.0})
        df2 = pd.DataFrame({"date": dates2, "value": 2.0})
        sfact.save("momentum", df1)
        sfact.save("momentum", df2)
        loaded = sfact.load("momentum")
        assert not loaded.index.has_duplicates

    def test_last_date(self, tmp_factor_dir):
        dates = pd.date_range("2024-01-02", "2024-05-31", freq="B")
        df = pd.DataFrame({"date": dates, "value": 1.0})
        sfact.save("momentum", df)
        assert sfact.last_date("momentum") == "2024-05-31"

    def test_exists(self, tmp_factor_dir):
        assert not sfact.exists("momentum")
        df = pd.DataFrame({"date": [pd.Timestamp("2024-01-02")], "value": [1.0]})
        sfact.save("momentum", df)
        assert sfact.exists("momentum")

    def test_load_nonexistent(self, tmp_factor_dir):
        assert sfact.load("nonexistent") is None

    def test_save_none_noop(self, tmp_factor_dir):
        sfact.save("momentum", None)
        assert sfact.load("momentum") is None


def _wide(rows: dict) -> pd.DataFrame:
    """构造 date x code 宽表：rows = {'2026-12-16': {'600519': 0.05, ...}, ...}"""
    df = pd.DataFrame.from_dict(rows, orient="index").astype(float)
    df.index = pd.to_datetime(df.index)
    df.index.name = "date"
    return df


class TestFactorFrame:
    """横截面宽表契约（FactorFrame）：docs/data.md 2.4"""

    BASE = {
        "2026-12-16": {"600519": 0.05, "000001": -0.01, "000858": 0.03},
        "2026-12-17": {"600519": 0.06, "000001": -0.02, "000858": 0.04},
    }

    def test_wide_roundtrip(self, tmp_factor_dir):
        df = _wide(self.BASE)
        sfact.save("mom20", df)
        out = sfact.load("mom20")
        assert out.shape == (2, 3)
        assert isinstance(out.index, pd.DatetimeIndex)
        assert list(out.columns) == ["000001", "000858", "600519"]  # 列有序
        assert out.loc["2026-12-17", "000858"] == pytest.approx(0.04)

    def test_wide_incremental_keeps_missing_columns(self, tmp_factor_dir):
        """核心回归（复现 2026-12-20 实测）：增量批次含重叠日期 12-18 但未带 000858，
        旧实现按整行覆盖会把 12-18 的 000858 从 0.04 静默抹成 NaN"""
        sfact.save("mom20", _wide({
            "2026-12-16": {"600519": 0.05, "000001": -0.01, "000858": 0.04},
            "2026-12-17": {"600519": 0.06, "000001": -0.02, "000858": 0.04},
            "2026-12-18": {"600519": 0.07, "000001": -0.01, "000858": 0.04},
        }))
        delta = _wide({
            "2026-12-18": {"600519": 0.071, "000001": -0.012},   # 重叠日，只带 2 只
            "2026-12-19": {"600519": 0.068, "000001": -0.015},   # 新增日
        })
        sfact.save("mom20", delta)
        out = sfact.load("mom20")
        assert out.shape == (4, 3)
        assert out.loc["2026-12-18", "000858"] == pytest.approx(0.04)   # 改前为 NaN
        assert out.loc["2026-12-18", "600519"] == pytest.approx(0.071)
        assert out.loc["2026-12-19", "000858"] != out.loc["2026-12-19", "000858"]  # 新日未带 → NaN
        assert out.loc["2026-12-19", "600519"] == pytest.approx(0.068)

    def test_wide_overlapping_dates_keep_partial_batch(self, tmp_factor_dir):
        """重叠日期 + 只带部分标的：被带的列取新值，未带的列保留旧值"""
        sfact.save("mom20", _wide(self.BASE))
        delta = _wide({
            "2026-12-17": {"600519": 0.09, "000001": -0.03},
        })
        sfact.save("mom20", delta)
        out = sfact.load("mom20")
        assert out.loc["2026-12-17", "600519"] == pytest.approx(0.09)
        assert out.loc["2026-12-17", "000001"] == pytest.approx(-0.03)
        assert out.loc["2026-12-17", "000858"] == pytest.approx(0.04)  # 未被抹
        assert out.shape == (2, 3)

    def test_wide_new_columns_appended(self, tmp_factor_dir):
        sfact.save("mom20", _wide(self.BASE))
        sfact.save("mom20", _wide({"2026-12-17": {"300750": 0.11}}))
        out = sfact.load("mom20")
        assert "300750" in out.columns
        assert out.loc["2026-12-17", "300750"] == pytest.approx(0.11)
        assert out.loc["2026-12-16", "300750"] != out.loc["2026-12-16", "300750"]  # NaN
        assert out.loc["2026-12-17", "000858"] == pytest.approx(0.04)  # 同日其他列不被抹

    def test_wide_nan_in_batch_does_not_erase(self, tmp_factor_dir):
        sfact.save("mom20", _wide(self.BASE))
        sfact.save("mom20", _wide({"2026-12-17": {"000858": None}}))
        out = sfact.load("mom20")
        assert out.loc["2026-12-17", "000858"] == pytest.approx(0.04)

    def test_wide_replace_clears_old(self, tmp_factor_dir):
        sfact.save("mom20", _wide(self.BASE))
        sfact.replace("mom20", _wide({"2026-12-18": {"600519": 0.07}}))
        out = sfact.load("mom20")
        assert out.shape == (1, 1)
        assert list(out.columns) == ["600519"]

    def test_wide_date_column_auto_index(self, tmp_factor_dir):
        df = pd.DataFrame({
            "date": pd.to_datetime(["2026-12-16", "2026-12-17"]),
            "600519": [0.05, 0.06],
        })
        sfact.save("mom20", df)
        out = sfact.load("mom20")
        assert isinstance(out.index, pd.DatetimeIndex)
        assert "date" not in out.columns

    def test_wide_rejects_multiindex(self, tmp_factor_dir):
        """(date, code) 长表必须明确报错，不得静默强转"""
        idx = pd.MultiIndex.from_product(
            [pd.date_range("2026-12-16", periods=2), ["600519", "000001"]],
            names=["date", "code"],
        )
        df = pd.DataFrame({"value": [1.0, 2.0, 3.0, 4.0]}, index=idx)
        with pytest.raises(TypeError, match="宽表"):
            sfact.save("mom20", df)
        assert not sfact.exists("mom20")

    def test_wide_rejects_non_datetime_index(self, tmp_factor_dir):
        df = pd.DataFrame({"600519": [0.05]}, index=["not-a-date"])
        with pytest.raises(TypeError):
            sfact.save("mom20", df)

    def test_wide_slice_and_codes(self, tmp_factor_dir):
        sfact.save("mom20", _wide(self.BASE))
        out = sfact.load("mom20", start="2026-12-17")
        assert len(out) == 1
        out = sfact.load("mom20", end="2026-12-16")
        assert len(out) == 1
        out = sfact.load("mom20", codes=["600519"])
        assert list(out.columns) == ["600519"]
        assert sfact.load("mom20", codes=["999999"]) is None
        assert sfact.last_date("mom20") == "2026-12-17"

    def test_per_code_mode_keeps_row_replace(self, tmp_factor_dir):
        """单标的时序形态保持原语义（按日期整行覆盖），不受宽表契约影响"""
        d = pd.date_range("2026-01-01", periods=2)
        sfact.save("ts", pd.DataFrame({"value": [1.0, 2.0]}, index=d), code="600519")
        sfact.save("ts", pd.DataFrame({"value": [9.0]}, index=d[:1]), code="600519")
        out = sfact.load("ts", code="600519")
        assert out.loc[d[0], "value"] == 9.0
        assert out.loc[d[1], "value"] == 2.0
