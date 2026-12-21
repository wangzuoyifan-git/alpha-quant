"""
test_events_unlock_forecast.py — E2 新增事件类型：限售股解禁（unlock）与业绩预告（forecast）

接口口径来自 2026-12-20 的实测（见 docs/data.md 2.7 节）：
  - 解禁的清单和合计数取自东方财富解禁表（RPT_LIFT_STAGE），每只股票每个解禁日一行；
    Tushare share_float 按股东逐行返回，单次 10000 行会被截断，只用来补充前几大股东
  - forecast 只接受单个公告日或单只股票，周六也有公告，必须按自然日抓取
全部用例离线运行，不访问任何接口。
"""
import json
import logging
import sys
import types
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import data.downloader_events as de
import data.store_events as se


# ---------------------------------------------------------------- 夹具

@pytest.fixture
def events_dir(tmp_path, monkeypatch):
    """临时事件目录：企业事件、同步断点都写到 tmp_path。"""
    monkeypatch.setattr(se, "BASE_DIR", tmp_path)
    monkeypatch.setattr(se, "E2_CORP_DIR", tmp_path / "corporate")
    monkeypatch.setattr(se, "SYNC_META_FILE", tmp_path / "_sync_meta.json")
    (tmp_path / "corporate").mkdir()
    return tmp_path


def _no_throttle(monkeypatch):
    monkeypatch.setattr(de, "_api_call", lambda fn, key, **kw: fn(**kw))


def _em_lift_df():
    """东方财富解禁表的两行：股数单位是万股，两个比例是接口原样返回的小数（0.000143 表示 0.0143%）。
    第二行实际解禁数量为 0（延期），取计划数量。"""
    return pd.DataFrame([
        {"SECURITY_CODE": "688256", "SECURITY_NAME_ABBR": "寒武纪", "FREE_DATE": "2026-12-25 00:00:00",
         "CURRENT_FREE_SHARES": 20.0, "ABLE_FREE_SHARES": 25.0, "FREE_RATIO": 0.000286,
         "TOTAL_RATIO": 0.000143, "FREE_SHARES_TYPE": "股权激励限售股份,首发原股东限售股份",
         "BATCH_HOLDER_NUM": 3},
        {"SECURITY_CODE": "002446", "SECURITY_NAME_ABBR": "盛路通信", "FREE_DATE": "2026-12-25 00:00:00",
         "CURRENT_FREE_SHARES": 0.0, "ABLE_FREE_SHARES": 6.0, "FREE_RATIO": 0.000009,
         "TOTAL_RATIO": 0.000005, "FREE_SHARES_TYPE": "股权激励限售股份", "BATCH_HOLDER_NUM": None},
    ])


def _unlock_df():
    """Tushare share_float 的股东行：688256 三个股东，其中一个随两条公告各出现一次且股数不同。"""
    return pd.DataFrame({
        "ts_code": ["688256.SH", "688256.SH", "688256.SH", "688256.SH"],
        "ann_date": ["20241224", "20241224", "20240607", "20240608"],
        "float_date": ["20261225", "20261225", "20261225", "20261225"],
        "float_share": [50000.0, 100000.0, 200000.0, 240000.0],
        "float_ratio": [0.0357, 0.0714, 0.1, 0.12],
        "holder_name": ["甘露", "王胜", "宁波富佳控股有限公司", "宁波富佳控股有限公司"],
        "share_type": ["股权激励限售流通", "股权激励限售流通", "首发原股东限售股份", "首发原股东限售股份"],
    })


class _FakeEM:
    """记录调用时使用的过滤条件；可指定某一天抛错。

    只有解禁日 2026-12-25 有数据；按股票代码查询时只返回该股票的行。
    其余日期没有解禁，返回空表。
    """

    def __init__(self, fail_day=None):
        self.filters = []
        self.fail_day = fail_day

    def __call__(self, flt):
        self.filters.append(flt)
        if self.fail_day and self.fail_day in flt:
            raise RuntimeError("ConnectionError")
        if "2026-12-25" in flt:
            return _em_lift_df()
        if "SECURITY_CODE" in flt:
            code = flt.split('"')[1]
            df = _em_lift_df()
            return df[df["SECURITY_CODE"] == code].reset_index(drop=True)
        return pd.DataFrame()


def _use_em(monkeypatch, fail_day=None):
    fake = _FakeEM(fail_day)
    monkeypatch.setattr(de, "_em_lift_stage", fake)
    return fake


def _forecast_df():
    """同一只股票的三条预告（公告日各不相同）；净利润单位为万元。"""
    base = {"ts_code": "688256.SH", "end_date": "20251231",
            "first_ann_date": "20250829", "update_flag": "0", "change_reason": "说明"}
    return pd.DataFrame([
        dict(base, ann_date="20260131", type="扭亏", p_change_min=508.9855, p_change_max=575.3074,
             net_profit_min=185000.0, net_profit_max=215000.0, last_parent_net=-45233.88,
             summary="预计:净利润185000-215000"),
        dict(base, ann_date="20260130", type="预减", p_change_min=-30.0, p_change_max=-10.0,
             net_profit_min=100.0, net_profit_max=120.0, last_parent_net=150.0,
             summary="预计:净利润100-120"),
        dict(base, ann_date="20260125", type="续亏", p_change_min=None, p_change_max=None,
             net_profit_min=-500.0, net_profit_max=-300.0, last_parent_net=-400.0,
             summary="预计:净利润-500--300", change_reason="亏" * 400),
    ])


class _Pro:
    """记录调用的假 Tushare；可指定某一天的 forecast 抛错。"""

    def __init__(self, fail_day=None, big_day=None):
        self.calls = []
        self.fail_day = fail_day
        self.big_day = big_day

    def share_float(self, ts_code=None, ann_date=None, float_date=None, start_date=None, end_date=None):
        self.calls.append(("share_float", ts_code, ann_date, float_date, start_date, end_date))
        if float_date and float_date == self.big_day:
            df = _unlock_df().iloc[[0]]
            return pd.concat([df] * 10000, ignore_index=True)
        return _unlock_df()

    # 旧有类型：返回空表即可（这些路径另有用例覆盖）
    def stk_holdertrade(self, **kw):
        return pd.DataFrame()

    def repurchase(self, **kw):
        return pd.DataFrame()

    def pledge_stat(self, **kw):
        return pd.DataFrame()

    def dividend(self, **kw):
        return pd.DataFrame()

    def trade_cal(self, **kw):
        return pd.DataFrame({"cal_date": []})

    def forecast(self, ts_code=None, ann_date=None):
        self.calls.append(("forecast", ts_code, ann_date))
        if self.fail_day and ann_date == self.fail_day:
            raise RuntimeError("每分钟最多访问该接口")
        if ts_code is None and ann_date != "20260131":
            return pd.DataFrame(columns=_forecast_df().columns)
        return _forecast_df()


# ---------------------------------------------------------------- 行 -> 事件

class TestUnlockBuilder:
    def test_em_row_to_event(self):
        e = de._unlock_events_from_em(_em_lift_df())[0]
        assert e["event_type"] == "unlock" and e["code"] == "688256" and e["source"] == "eastmoney"
        assert e["date"] == "2026-12-25" and e["end_date"] is None
        assert e["event_id"] == "unlock_688256.SH_20261225"
        d = e["detail"]
        assert d["float_share"] == 200000.0 and d["planned_share"] == 250000.0     # 万股 -> 股
        assert d["float_ratio"] == pytest.approx(0.0143) and d["float_ratio_of_float"] == pytest.approx(0.0286)
        # 接口返回的是小数，入库时乘 100 变成 %：占总股本 / 占流通股本
        assert d["share_types"] == ["股权激励限售股份", "首发原股东限售股份"]
        assert d["holder_count"] == 3 and d["holders_complete"] is False
        assert d["top_holders"] == [] and d["ann_date"] is None

    def test_postponed_unlock_uses_planned_share(self):
        e = de._unlock_events_from_em(_em_lift_df())[1]
        assert e["code"] == "002446" and e["event_id"] == "unlock_002446.SZ_20261225"
        d = e["detail"]
        assert d["float_share"] == 60000.0 and d["planned_share"] == 60000.0
        assert d["holder_count"] is None

    def test_bj_code_suffix(self):
        df = _em_lift_df().iloc[[0]].assign(SECURITY_CODE="920478")
        assert de._unlock_events_from_em(df)[0]["event_id"] == "unlock_920478.BJ_20261225"

    def test_ratio_converted_from_fraction_to_percent(self):
        """真实返回值：寒武纪 2024-01-02 的占比是 0.360407（小数），入库为 36.0407%，与 Tushare 的 36.0407% 一致。"""
        df = _em_lift_df().iloc[[0]].assign(FREE_DATE="2024-01-02 00:00:00", CURRENT_FREE_SHARES=15014.3626,
                                          ABLE_FREE_SHARES=15014.3626, TOTAL_RATIO=0.360407167305,
                                          FREE_RATIO=0.360407167305)
        d = de._unlock_events_from_em(df)[0]["detail"]
        assert d["float_ratio"] == pytest.approx(36.0407) and d["float_ratio_of_float"] == pytest.approx(36.0407)
        assert d["float_share"] == pytest.approx(150143626.0)

    def test_missing_ratio_is_none(self):
        df = _em_lift_df().iloc[[0]].assign(TOTAL_RATIO=None, FREE_RATIO=None)
        d = de._unlock_events_from_em(df)[0]["detail"]
        assert d["float_ratio"] is None and d["float_ratio_of_float"] is None

    def test_empty(self):
        assert de._unlock_events_from_em(pd.DataFrame()) == []


class TestForecastBuilder:
    def test_fields_and_units(self):
        evs = de._forecast_events_from_df(_forecast_df())
        assert [e["detail"]["type"] for e in evs] == ["扭亏", "预减", "续亏"]
        e = evs[0]
        assert e["event_type"] == "forecast"
        assert e["date"] == "2026-01-31" and e["end_date"] is None
        assert e["event_id"] == "forecast_688256.SH_20260131_20251231"
        assert e["detail"]["report_period"] == "2025-12-31"
        assert e["detail"]["net_profit_min"] == 185000.0          # 万元，原样保存
        assert e["detail"]["p_change_max"] == 575.3074
        assert e["detail"]["last_parent_net"] == -45233.88
        assert e["detail"]["first_ann_date"] == "2025-08-29"

    def test_missing_numbers_are_none(self):
        evs = de._forecast_events_from_df(_forecast_df())
        d = evs[2]["detail"]
        assert d["p_change_min"] is None and d["p_change_max"] is None

    def test_change_reason_truncated(self):
        d = de._forecast_events_from_df(_forecast_df())[2]["detail"]
        assert len(d["change_reason"]) == 300

    def test_same_key_keeps_last_row(self):
        df = pd.concat([_forecast_df().iloc[[0]], _forecast_df().iloc[[0]]], ignore_index=True)
        df.loc[1, "summary"] = "修正后的说明"
        evs = de._forecast_events_from_df(df)
        assert len(evs) == 1 and evs[0]["detail"]["summary"] == "修正后的说明"

    def test_row_without_ann_date_dropped(self):
        df = _forecast_df().iloc[[0]].copy()
        df["ann_date"] = [None]
        assert de._forecast_events_from_df(df) == []


# ---------------------------------------------------------------- 批量抓取与断点

class TestBatch:
    def test_unlock_one_em_query_per_float_day(self, monkeypatch, events_dir):
        """清单按解禁日逐日取自东方财富：更新窗口内的各天 + 今天起 30 天，连续自然日，每天一次。"""
        _no_throttle(monkeypatch)
        em = _use_em(monkeypatch)
        pro = _Pro()
        monkeypatch.setattr(de, "_get_pro", lambda: pro)
        by_code, stats = de._collect_corp_events_batch(
            pro, "2026-12-01", "2026-12-20", 26, 10, 10, today=date(2026, 12, 20))
        days = [f.split("'")[1] for f in em.filters]
        assert len(days) == len(set(days)) == 49                         # 12-01 起到 01-18
        assert days[0] == "2026-12-01" and days[-1] == "2027-01-18"
        assert stats["unlock"] == 2 and stats["fail"] == 0                # 东财两行即两条事件
        assert all(e["source"] == "eastmoney" for evs in by_code.values() for e in evs
                   if e["event_type"] == "unlock")

    def test_unlock_holders_from_tushare_latest_announcement(self, monkeypatch, events_dir):
        """前几大股东取自 Tushare；同一股东随两条公告各出现一次且股数不同（转增），取最新公告。"""
        _no_throttle(monkeypatch)
        _use_em(monkeypatch)
        pro = _Pro()
        monkeypatch.setattr(de, "_get_pro", lambda: pro)
        events, fails = de._collect_unlock_batch(pro, "2026-12-25", "2026-12-25", None)
        assert fails == 0
        holder_calls = [c for c in pro.calls if c[0] == "share_float"]
        assert len(holder_calls) == 1 and holder_calls[0][3] == "20261225"
        e = next(x for x in events if x["code"] == "688256")
        d = e["detail"]
        assert d["top_holders"] == ["宁波富佳控股有限公司", "王胜", "甘露"] and d["holders_complete"] is True
        assert d["ann_date"] == "2024-06-07"                              # 最早的公告日
        assert d["holder_count"] == 3 and d["float_share"] == 200000.0    # 合计数仍以东财为准

    def test_unlock_truncated_holders_marked_incomplete(self, monkeypatch, events_dir):
        """Tushare 当日返回行数达到上限：股东明细不完整，标记为不完整，但清单和合计数不受影响。"""
        _no_throttle(monkeypatch)
        _use_em(monkeypatch)
        pro = _Pro(big_day="20261225")
        monkeypatch.setattr(de, "_get_pro", lambda: pro)
        events, fails = de._collect_unlock_batch(pro, "2026-12-25", "2026-12-25", None)
        assert fails == 0 and len(events) == 2
        assert all(e["detail"]["holders_complete"] is False for e in events)

    def test_unlock_tushare_failure_keeps_em_events(self, monkeypatch, events_dir):
        """Tushare 补充股东失败时，东财的事件照常保留，只记一次失败。"""
        _no_throttle(monkeypatch)
        _use_em(monkeypatch)
        pro = _Pro()
        pro.share_float = lambda **kw: (_ for _ in ()).throw(RuntimeError("每分钟最多访问该接口"))
        monkeypatch.setattr(de, "_get_pro", lambda: pro)
        events, fails = de._collect_unlock_batch(pro, "2026-12-25", "2026-12-25", None)
        assert fails == 1 and len(events) == 2
        assert all(e["detail"]["top_holders"] == [] for e in events)

    def test_unlock_em_failure_counted(self, monkeypatch, events_dir):
        """东方财富某一天取不到：计一次失败，不影响其他日期。"""
        _no_throttle(monkeypatch)
        _use_em(monkeypatch, fail_day="2026-12-25")
        monkeypatch.setattr(de, "_get_pro", lambda: _Pro())
        events, fails = de._collect_unlock_batch(pro=None, start="2026-12-24", end="2026-12-25", today=None)
        assert fails == 1 and events == []

    def test_em_pagination_and_failure_flag(self, monkeypatch):
        """东财接口每页 500 行：按页数取全；success=false 时抛错，不能当作「当天没有解禁」。"""
        pages = {1: {"success": True, "result": {"pages": 2, "data": [{"SECURITY_CODE": "1"}] * 2}},
                 2: {"success": True, "result": {"pages": 2, "data": [{"SECURITY_CODE": "2"}]}}}
        seen = []

        def fake_get(url, params, timeout):
            seen.append(params["pageNumber"])
            page = int(params["pageNumber"])
            return types.SimpleNamespace(json=lambda: pages[page])
        monkeypatch.setattr(de.requests, "get", fake_get)
        assert len(de._em_lift_stage("(FREE_DATE='2026-12-25')")) == 3 and seen == ["1", "2"]

        monkeypatch.setattr(de.requests, "get",
                            lambda url, params, timeout: types.SimpleNamespace(
                                json=lambda: {"success": False, "message": "error", "result": None}))
        with pytest.raises(RuntimeError):
            de._em_lift_stage("(FREE_DATE='2026-12-25')")

    def test_em_no_data_is_not_failure(self, monkeypatch):
        """当天没有解禁时接口返回 success=false、code=9201、「返回数据为空」：按没有数据处理，不抛错。"""
        monkeypatch.setattr(de.requests, "get",
                            lambda url, params, timeout: types.SimpleNamespace(
                                json=lambda: {"success": False, "code": 9201,
                                              "message": "返回数据为空", "result": None}))
        df = de._em_lift_stage("(FREE_DATE='2026-10-10')")
        assert df.empty and list(df.columns) == []
        assert de._unlock_events_from_em(df) == []

    def test_unlock_no_data_day_not_counted_as_failure(self, monkeypatch, events_dir):
        """周末等没有解禁的日子不计失败；Tushare 也不会被调用。"""
        _no_throttle(monkeypatch)
        em = _use_em(monkeypatch)
        pro = _Pro()
        events, fails = de._collect_unlock_batch(pro, "2026-12-24", "2026-12-26", None)
        assert fails == 0 and [e["code"] for e in events] == ["688256", "002446"]
        assert pro.calls == [("share_float", None, None, "20261225", None, None)]   # 只查有解禁的那一天
        assert len(em.filters) == 3

    def test_forecast_by_calendar_day_and_checkpoint_saved(self, monkeypatch, events_dir):
        _no_throttle(monkeypatch)
        pro = _Pro()
        days = [c[2] for c in _collect_forecast(monkeypatch, pro, "2026-01-30", "2026-02-02")]
        assert days == ["20260130", "20260131", "20260201", "20260202"]   # 含周六、周日
        assert se.sync_meta()["forecast_done"] == "2026-02-02"

    def test_forecast_resumes_after_checkpoint(self, monkeypatch, events_dir):
        _no_throttle(monkeypatch)
        se.save_sync_meta({"forecast_done": "2026-01-31"})
        pro = _Pro()
        days = [c[2] for c in _collect_forecast(monkeypatch, pro, "2026-01-01", "2026-02-02")]
        assert days == ["20260201", "20260202"]            # 断点之前不再请求

    def test_forecast_nothing_to_do(self, monkeypatch, events_dir):
        _no_throttle(monkeypatch)
        se.save_sync_meta({"forecast_done": "2026-02-02"})
        pro = _Pro()
        assert _collect_forecast(monkeypatch, pro, "2026-01-01", "2026-02-02") == []

    def test_forecast_checkpoint_stops_before_failed_day(self, monkeypatch, events_dir):
        _no_throttle(monkeypatch)
        pro = _Pro(fail_day="20260131")
        _use_em(monkeypatch)
        by_code, stats = de._collect_corp_events_batch(
            pro, "2026-01-30", "2026-02-02", 26, 10, 10, today=date(2026, 1, 30))
        assert stats["fail"] == 1
        assert se.sync_meta()["forecast_done"] == "2026-01-30"   # 31 日失败，断点停在 30 日


def _collect_forecast(monkeypatch, pro, start, end):
    """按批量方式抓取 [start, end]，返回其中的 forecast 调用。"""
    monkeypatch.setattr(de, "_get_pro", lambda: pro)
    _use_em(monkeypatch)
    de._collect_corp_events_batch(pro, start, end, 26, 10, 10, today=date(2026, 1, 30))
    return [c for c in pro.calls if c[0] == "forecast"]


# ---------------------------------------------------------------- 指定股票与查询接口

class TestPerStockAndQuery:
    def test_per_stock_fetch(self, monkeypatch):
        _no_throttle(monkeypatch)
        pro = _Pro()
        monkeypatch.setattr(de, "_get_pro", lambda: pro)
        em = _use_em(monkeypatch)
        unlock = de._fetch_unlock("688256.SH")
        forecast = de._fetch_forecast("688256.SH")
        assert unlock[0]["event_type"] == "unlock" and unlock[0]["code"] == "688256"
        assert em.filters == ['(SECURITY_CODE="688256")']
        assert pro.calls[-1][0] == "forecast" and pro.calls[-1][1] == "688256.SH"
        assert len(forecast) == 3 and forecast[0]["code"] == "688256"

    def test_codes_path_saves_new_types(self, monkeypatch, events_dir):
        _no_throttle(monkeypatch)
        _use_em(monkeypatch)
        monkeypatch.setattr(de, "_get_pro", lambda: _Pro())
        res = de.download_all_corp_events(codes=["688256.SH"], start="2026-01-01", end="2026-01-31")
        assert res["unlock"] == 1 and res["forecast"] == 3
        types = {e["event_type"] for e in se.load_corp_events("688256")}
        assert {"unlock", "forecast"} <= types

    def test_upcoming_unlocks_window(self, events_dir):
        se.save_corp_events("688256", [
            {"event_id": "unlock_688256.SH_20270105", "event_type": "unlock", "date": "2027-01-05",
             "end_date": None, "detail": {"float_ratio": 5.0}},
            {"event_id": "unlock_688256.SH_20270301", "event_type": "unlock", "date": "2027-03-01",
             "end_date": None, "detail": {"float_ratio": 1.0}},
            {"event_id": "dividend_1", "event_type": "dividend", "date": "2027-01-06", "end_date": None},
        ])
        got = se.upcoming_unlocks("688256", as_of="2026-12-20", within_days=30)
        assert [e["event_id"] for e in got] == ["unlock_688256.SH_20270105"]
        assert se.upcoming_unlocks("000001") == []

    def test_latest_and_negative_forecast(self, events_dir):
        se.save_corp_events("688256", [
            {"event_id": "forecast_688256.SH_20251030_20250930", "event_type": "forecast",
             "date": "2025-10-30", "end_date": None, "detail": {"type": "预增"}},
            {"event_id": "forecast_688256.SH_20260131_20251231", "event_type": "forecast",
             "date": "2026-01-31", "end_date": None, "detail": {"type": "续亏", "net_profit_max": -300.0}},
        ])
        assert se.latest_forecast("688256")["date"] == "2026-01-31"
        assert se.latest_forecast("000001") is None
        assert se.has_negative_forecast("688256", as_of="2026-02-15", within_days=90)
        assert not se.has_negative_forecast("688256", as_of="2026-06-30", within_days=90)   # 超出窗口

    def test_negative_forecast_by_profit_even_if_type_is_neutral(self, events_dir):
        se.save_corp_events("000001", [
            {"event_id": "forecast_000001.SZ_20260131_20251231", "event_type": "forecast",
             "date": "2026-01-31", "end_date": None,
             "detail": {"type": "不确定", "net_profit_max": -10.0}},
        ])
        assert se.has_negative_forecast("000001", as_of="2026-02-15", within_days=90)


# ---------------------------------------------------------------- 同步断点文件

class TestSyncMeta:
    def test_missing_file_means_no_checkpoint(self, events_dir):
        assert se.sync_meta() == {}
