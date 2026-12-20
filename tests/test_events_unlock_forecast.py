"""
test_events_unlock_forecast.py — E2 新增事件类型：限售股解禁（unlock）与业绩预告（forecast）

接口口径来自 2026-12-20 对 Tushare 的实测（见 docs/data.md 2.7 节）：
  - share_float 一行对应一个股东，需按「股票 + 解禁日」聚合；可按公告日区间或单个解禁日查询
  - forecast 只接受单个公告日或单只股票，周六也有公告，必须按自然日抓取
全部用例离线运行，不访问 Tushare。
"""
import json
import sys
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


def _unlock_df():
    return pd.DataFrame({
        "ts_code": ["688256.SH", "688256.SH", "688256.SH", "000001.SZ"],
        "ann_date": ["20241224", "20241224", "20241225", "20260101"],
        "float_date": ["20261225", "20261225", "20261225", None],
        "float_share": [50000.0, 100000.0, 50000.0, 1000.0],
        "float_ratio": [0.0357, 0.0714, 0.0357, 0.01],
        "holder_name": ["甘露", "王胜", "张鑫", "无名"],
        "share_type": ["股权激励限售流通", "股权激励限售流通", "首发原股东限售股份", "定增股份"],
    })


def test_unlock_duplicate_announcements_deduplicated():
    """同一笔解禁随两条公告各出现一次（实测 301459 占比因此算成 149.8%），聚合前必须去重。"""
    row = {"ts_code": "301459.SZ", "float_date": "20240613", "float_share": 208.0, "float_ratio": 0.0003,
           "holder_name": "某基金", "share_type": "首发战略配售股份"}
    df = pd.DataFrame([dict(row, ann_date="20231212"), dict(row, ann_date="20240607")])
    evs = de._unlock_events_from_df(df)
    assert len(evs) == 1
    assert evs[0]["detail"]["float_share"] == 208.0 and evs[0]["detail"]["holder_count"] == 1
    assert evs[0]["detail"]["ann_date"] == "2023-12-12"       # 保留最早的公告日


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

    def __init__(self, fail_day=None):
        self.calls = []
        self.fail_day = fail_day

    def share_float(self, ts_code=None, ann_date=None, float_date=None, start_date=None, end_date=None):
        self.calls.append(("share_float", ts_code, ann_date, float_date, start_date, end_date))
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
    def test_rows_aggregated_per_stock_and_date(self):
        evs = de._unlock_events_from_df(_unlock_df())
        assert len(evs) == 1                          # 没有解禁日的行丢弃
        e = evs[0]
        assert e["event_type"] == "unlock"
        assert e["code"] == "688256"
        assert e["date"] == "2026-12-25" and e["end_date"] is None
        assert e["event_id"] == "unlock_688256.SH_20261225"
        d = e["detail"]
        assert d["float_share"] == 200000.0 and d["holder_count"] == 3
        assert abs(d["float_ratio"] - (0.0357 + 0.0714 + 0.0357)) < 1e-9
        assert d["ann_date"] == "2024-12-24"         # 最早的公告日
        assert set(d["share_types"]) == {"股权激励限售流通", "首发原股东限售股份"}
        assert d["top_holders"][0] == "王胜" and len(d["top_holders"]) == 3

    def test_empty(self):
        assert de._unlock_events_from_df(pd.DataFrame()) == []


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
    def test_unlock_fetched_by_ann_range_and_upcoming_float_days(self, monkeypatch, events_dir):
        _no_throttle(monkeypatch)
        pro = _Pro()
        monkeypatch.setattr(de, "_get_pro", lambda: pro)
        by_code, stats = de._collect_corp_events_batch(
            pro, "2026-12-01", "2026-12-20", 26, 10, 10, today=date(2026, 12, 20))
        ann_calls = [c for c in pro.calls if c[0] == "share_float" and c[4] is not None]
        assert ann_calls[0][4:6] == ("20261201", "20261207")      # 按公告日分段
        float_calls = [c[3] for c in pro.calls if c[0] == "share_float" and c[3] is not None]
        assert float_calls[0] == "20261220" and float_calls[-1] == "20270118"   # 未来 30 天逐日
        assert stats["unlock"] >= 1
        assert any(e["event_type"] == "unlock" for evs in by_code.values() for e in evs)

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
        by_code, stats = de._collect_corp_events_batch(
            pro, "2026-01-30", "2026-02-02", 26, 10, 10, today=date(2026, 1, 30))
        assert stats["fail"] == 1
        assert se.sync_meta()["forecast_done"] == "2026-01-30"   # 31 日失败，断点停在 30 日


def _collect_forecast(monkeypatch, pro, start, end):
    """按批量方式抓取 [start, end]，返回其中的 forecast 调用。"""
    monkeypatch.setattr(de, "_get_pro", lambda: pro)
    de._collect_corp_events_batch(pro, start, end, 26, 10, 10, today=date(2026, 1, 30))
    return [c for c in pro.calls if c[0] == "forecast"]


# ---------------------------------------------------------------- 指定股票与查询接口

class TestPerStockAndQuery:
    def test_per_stock_fetch(self, monkeypatch):
        _no_throttle(monkeypatch)
        pro = _Pro()
        monkeypatch.setattr(de, "_get_pro", lambda: pro)
        unlock = de._fetch_unlock("688256.SH")
        forecast = de._fetch_forecast("688256.SH")
        assert unlock[0]["event_type"] == "unlock"
        assert pro.calls[-2][1] == "688256.SH" and pro.calls[-1][1] == "688256.SH"
        assert len(forecast) == 3 and forecast[0]["code"] == "688256"

    def test_codes_path_saves_new_types(self, monkeypatch, events_dir):
        _no_throttle(monkeypatch)
        monkeypatch.setattr(de, "_get_pro", lambda: _Pro())
        res = de.download_all_corp_events(codes=["688256.SH"], start="2026-01-01", end="2026-01-31")
        assert res["unlock"] >= 1 and res["forecast"] == 3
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
