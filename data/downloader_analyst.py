"""analyst 域下载器：按交易日批量抓取 Tushare report_rc（卖方盈利预测明细）。

⚠️ 接口限频 1 次/分钟（当前积分档），且单日批量只覆盖约 26 只股票——
    只能逐日抓取，回补历史很慢（默认每次调用间隔 61 秒）；本域不是全市场一致预期。
契约见 docs/data.md 2.10。
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta

import pandas as pd

import data.store_analyst as store
from data.store_analyst import normalize

logger = logging.getLogger(__name__)

RATE_SLEEP = 61.0   # 接口限频 1 次/分钟


def _trading_days(start: str, end: str) -> list[str]:
    """[start, end] 内的交易日（YYYYMMDD）。优先读本地交易日历，缺失时按工作日估算。"""
    s, e = pd.Timestamp(start), pd.Timestamp(end)
    cal = store.BASE_DIR.parent / "meta" / "calendar.parquet"
    try:
        if cal.exists():
            c = pd.read_parquet(cal)
            if "is_trading" in c.columns:
                c = c[c["is_trading"] == 1]
            idx = pd.DatetimeIndex(c.index)
            idx = idx[(idx >= s) & (idx <= e)]
            if len(idx):
                return sorted(idx.strftime("%Y%m%d"))
    except Exception:
        pass
    days = pd.bdate_range(s, e)
    return [d.strftime("%Y%m%d") for d in days]


class AnalystDownloader:
    def __init__(self, pro, sleep: float = RATE_SLEEP):
        self._pro = pro
        self._sleep = sleep

    def _fetch_days(self, days: list[str]) -> dict:
        rows = failed = 0
        for i, d in enumerate(days):
            try:
                raw = self._pro.report_rc(report_date=d)
            except Exception as e:
                failed += 1
                logger.warning(f"report_rc {d} 失败（跳过）: {e}")
                raw = None
            if raw is not None and not raw.empty:
                store.save(normalize(raw))
                rows += len(raw)
            if i < len(days) - 1:
                time.sleep(self._sleep)
        return {"days": len(days), "rows": rows, "failed": failed}

    def init_db(self, start: str, end: str | None = None,
                max_days: int | None = None) -> dict:
        """从 start 到 end 逐交易日抓取。max_days 限制本次最多抓多少天（长回补请分批执行）。"""
        end = end or datetime.now().strftime("%Y%m%d")
        days = _trading_days(start, end)
        if max_days:
            days = days[:max_days]
        return self._fetch_days(days)

    def update_db(self, days: int = 10) -> None:
        """增量：补已存最新日之后的交易日；库为空时取最近 N 个交易日。"""
        today = datetime.now().strftime("%Y%m%d")
        last = store.last_date()
        if last is None:
            start = (datetime.now() - timedelta(days=days * 2 + 10)).strftime("%Y%m%d")
            pending = _trading_days(start, today)[-days:]
        else:
            pending = _trading_days(last, today)[1:]      # 不含已抓的最后一日
        if not pending:
            return {"days": 0, "rows": 0, "failed": 0, "note": "已是最新"}
        return self._fetch_days(pending)
