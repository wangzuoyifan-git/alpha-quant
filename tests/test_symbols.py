"""
tests/test_symbols.py — 代码映射公共工具单元测试（docs/data.md 2.9）
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from data import symbols  # noqa: E402


class TestNormCode6:
    def test_strips_suffix_and_space(self):
        assert symbols.norm_code6("600519.SH") == "600519"
        assert symbols.norm_code6(" 000001.SZ ") == "000001"
        assert symbols.norm_code6("920819.BJ") == "920819"
        assert symbols.norm_code6("00700.HK") == "00700"

    def test_plain_code_unchanged(self):
        assert symbols.norm_code6("600519") == "600519"

    def test_non_string_input(self):
        assert symbols.norm_code6(600519) == "600519"


class TestStockTsCode:
    @pytest.mark.parametrize("code,expected", [
        ("600519", "600519.SH"),
        ("688256", "688256.SH"),
        ("000001", "000001.SZ"),
        ("300750", "300750.SZ"),
        ("002594", "002594.SZ"),
        ("430047", "430047.BJ"),
        ("830799", "830799.BJ"),
        ("870299", "870299.BJ"),
        ("920819", "920819.BJ"),   # 北交所新代码段，旧规则误归 SH
        ("900957", "900957.SH"),   # 沪市 B 股
        ("200011", "200011.SZ"),   # 深市 B 股
    ])
    def test_rules(self, code, expected):
        assert symbols.stock_ts_code(code) == expected

    def test_already_suffixed_is_idempotent(self):
        assert symbols.stock_ts_code("600519.SH") == "600519.SH"
        assert symbols.stock_ts_code("920819.BJ") == "920819.BJ"
        assert symbols.stock_ts_code("000001.sz") == "000001.SZ"


class TestFundTsCode:
    @pytest.mark.parametrize("code,expected", [
        ("159516", "159516.SZ"),
        ("161725", "161725.SZ"),
        ("180100", "180100.SZ"),
        ("510300", "510300.SH"),
        ("512880", "512880.SH"),
        ("588000", "588000.SH"),
    ])
    def test_rules(self, code, expected):
        assert symbols.fund_ts_code(code) == expected


class TestIndexTsCode:
    @pytest.mark.parametrize("code,expected", [
        ("000300", "000300.SH"),
        ("000688", "000688.SH"),
        ("399006", "399006.SZ"),
        ("399001", "399001.SZ"),
    ])
    def test_rules(self, code, expected):
        assert symbols.index_ts_code(code) == expected


class TestHkTsCode:
    def test_pads_to_five_digits(self):
        assert symbols.hk_ts_code("700") == "00700.HK"
        assert symbols.hk_ts_code("0700") == "00700.HK"
        assert symbols.hk_ts_code("00700") == "00700.HK"

    def test_already_suffixed(self):
        assert symbols.hk_ts_code("00700.HK") == "00700.HK"


class TestToTsCode:
    def test_dispatch_by_kind(self):
        assert symbols.to_ts_code("920819", kind="stock") == "920819.BJ"
        assert symbols.to_ts_code("159516", kind="fund") == "159516.SZ"
        assert symbols.to_ts_code("000300", kind="index") == "000300.SH"
        assert symbols.to_ts_code("700", kind="hk") == "00700.HK"

    def test_unknown_kind_rejected(self):
        with pytest.raises(ValueError):
            symbols.to_ts_code("600519", kind="whatever")

    def test_default_kind_is_stock(self):
        assert symbols.to_ts_code("600519") == "600519.SH"


class TestExistingCallSitesUseSharedRules:
    """已迁移的调用点必须与公共规则一致，防止再次分叉"""

    def test_downloader_tushare(self):
        from data.downloader_tushare import _ts_code
        assert _ts_code("920819") == "920819.BJ"
        assert _ts_code("600519") == "600519.SH"

    def test_downloader_moneyflow(self):
        from data.downloader_moneyflow import _to_ts_code
        assert _to_ts_code("920819") == "920819.BJ"   # 旧实现返回 .SH
        assert _to_ts_code("600519") == "600519.SH"
        assert _to_ts_code("000001") == "000001.SZ"
        assert _to_ts_code("600519.SH") == "600519.SH"

    def test_downloader_fund(self):
        from data.downloader_fund import _to_ts_code
        assert _to_ts_code("159516") == "159516.SZ"
        assert _to_ts_code("510300") == "510300.SH"

    def test_execution_normalize_code(self):
        from backtest.execution import normalize_code
        assert normalize_code("600519.SH") == "600519"
        assert normalize_code("000001.SZ") == "000001"
