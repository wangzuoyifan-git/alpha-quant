"""
财务原始科目下载器（docs/data.md 2.11）

来源 Tushare，必须逐只股票调用（按报告期全市场取需要 ts_code，当前积分档不允许）。
实测约 250 次/分钟；三张表 × 约 5200 只 ≈ 62 分钟，因此必须可断点续跑。

断点续跑的判定依据有两条，都满足才跳过一只股票：
  1. 最新报告期已到位——Tushare `disclosure_date`（披露计划/实际披露日，每个报告期一次调用）：
     对每只股票取「实际披露日 <= 今天」的最新报告期作为目标期，本地三张表都 >= 目标期才算到位。
     这样披露窗口期内（如 7/1~8/31）只重抓已披露的股票，未披露的不浪费调用。
     `disclosure_date` 不可用时退回兜底规则 fallback_period（季末满 45 天）。
  2. 历史已按不晚于本次的起始期抓过——store_finstmt._fetch_meta.json 逐只记录抓取时使用的起始期。
     把 start 改得更早时所有股票都会重抓一遍（调用次数不变，逐只调用本就返回全部报告期）。

用法:
  import tushare as ts
  from config.settings import DATA_SOURCE
  pro = ts.pro_api(DATA_SOURCE.get("tushare_token", ""))
  FinstmtDownloader(pro).update_db()            # 全市场，自 2015 年起，断点续跑
  FinstmtDownloader(pro).update_db(codes=["600519"])
"""
import logging
import time
from datetime import date, timedelta
from typing import Callable, Optional

import pandas as pd

import data.store_finstmt as store_fs
from data.symbols import stock_ts_code

logger = logging.getLogger(__name__)

# 存储类型 → (Tushare 接口名, 字段)
SPECS = {
    "income": ("income", "ts_code,end_date,ann_date,f_ann_date,update_flag,"
                          "total_revenue,revenue,n_income_attr_p,operate_profit"),
    "cashflow": ("cashflow", "ts_code,end_date,ann_date,f_ann_date,update_flag,"
                             "n_cashflow_act,c_pay_acq_const_fiolta,free_cashflow"),
    "fina": ("fina_indicator", "ts_code,end_date,ann_date,f_ann_date,update_flag,"
                                "q_netprofit_yoy,q_sales_yoy,ebitda,roe_waa,netprofit_margin"),
}
DEFAULT_START = "20150101"
_CALENDAR_PERIODS = 6           # 回看几个报告期的披露日历（覆盖约 1.5 年）


def _today() -> date:
    return date.today()


def _quarter_ends(today: date, n: int = _CALENDAR_PERIODS) -> list[str]:
    """从 today 所在或最近的季末起，向前列出 n 个季末（YYYYMMDD，降序）。"""
    out, y, m = [], today.year, today.month
    qm = 3 * ((m - 1) // 3 + 1)                 # 本季度末月份
    for _ in range(n):
        out.append(f"{y}{qm:02d}{pd.Timestamp(year=y, month=qm, day=1).days_in_month:02d}")
        qm -= 3
        if qm == 0:
            qm, y = 12, y - 1
    return out


def fallback_period(today: date) -> str:
    """兜底规则：最近一个「季末已满 45 天」的报告期（多数公司此时已披露）。"""
    for p in _quarter_ends(today, 3):
        qe = pd.Timestamp(p)
        if today >= (qe + pd.Timedelta(days=45)).date():
            return p
    return _quarter_ends(today, 3)[-1]


def disclosed_periods(pro, today: date) -> dict[str, str]:
    """各股票「已披露」的最新报告期 {6位代码: YYYYMMDD}。接口不可用时抛错，由调用方兜底。"""
    out: dict[str, str] = {}
    today_s = today.strftime("%Y%m%d")
    for period in _quarter_ends(today):
        cal = pro.disclosure_date(end_date=period)
        if cal is None or cal.empty:
            continue
        act = cal["actual_date"].astype(str).str.strip()
        done = cal[act.notna() & (act != "") & (act != "nan") & (act != "None") & (act <= today_s)]
        for ts_code in done["ts_code"]:
            code = str(ts_code).split(".")[0]
            if code not in out:                          # 季末降序遍历，首次出现即最新
                out[code] = period
    return out


class FinstmtDownloader:
    def __init__(self, pro, pause: float = 0.25, batch: int = 4, retries: int = 3):
        self.pro = pro
        self.pause = pause
        self.batch = batch
        self.retries = retries
        self._n_calls = 0

    def update_db(self, codes: Optional[list] = None, start: str = DEFAULT_START) -> dict:
        """抓取/更新三张报表。返回 {"updated": n, "skipped": n, "failed": n}。"""
        today = _today()
        if codes is None:
            from data import store_fundamental as store_fund
            codes = store_fund.list_codes("profit")
        if not codes:
            return {"updated": 0, "skipped": 0, "failed": 0}
        try:
            targets = disclosed_periods(self.pro, today)
        except Exception as e:
            logger.warning("disclosure_date 不可用，退回 45 天兜底规则: %s", e)
            p = fallback_period(today)
            targets = {str(c).split(".")[0]: p for c in codes}

        end = today.strftime("%Y%m%d")
        res = {"updated": 0, "skipped": 0, "failed": 0}
        done = store_fs.fetch_meta()["done"]           # {代码: 抓取时使用的起始期}
        for i, code in enumerate(codes, 1):
            code6 = str(code).split(".")[0]
            target = targets.get(code6)
            history_ok = done.get(code6, "99999999") <= start     # 已按不晚于本次的起始期抓过
            if target and history_ok and self._is_current(code6, target):
                res["skipped"] += 1
            elif self._fetch_one(code6, start, end):
                res["updated"] += 1
                done[code6] = start
            else:
                res["failed"] += 1                    # 抓取报错或三张表均无数据
            if i % 200 == 0:
                store_fs.save_fetch_meta({"done": done})
            if i % 500 == 0:
                logger.info("finstmt 进度 %d/%d: %s", i, len(codes), res)
        store_fs.save_fetch_meta({"done": done})
        return res

    def _is_current(self, code6: str, target: str) -> bool:
        tgt = pd.Timestamp(target)
        for t in store_fs.VALID_TYPES:
            ld = store_fs.last_date(code6, t)
            if ld is None or pd.Timestamp(ld) < tgt:
                return False
        return True

    def _throttle(self) -> None:
        """每满 batch 次调用暂停一次（实测约 250 次/分钟在 4 次一停、停 0.25 秒下稳定）。"""
        self._n_calls += 1
        if self.pause and self._n_calls % self.batch == 0:
            time.sleep(self.pause)

    def _fetch_one(self, code6: str, start: str, end: str) -> bool:
        ts_code = stock_ts_code(code6)
        ok_any = False
        for dtype, (api, fields) in SPECS.items():
            for attempt in range(1, self.retries + 1):
                try:
                    df = getattr(self.pro, api)(ts_code=ts_code, start_date=start,
                                                 end_date=end, fields=fields)
                    self._throttle()
                    if df is not None and not df.empty:
                        store_fs.save(code6, df, dtype)
                        ok_any = True
                    break
                except Exception as e:                 # 限频或网络错误：退避后重试
                    self._n_calls += 1
                    if attempt == self.retries:
                        logger.warning("finstmt %s/%s 抓取失败（忽略）: %s", dtype, code6, e)
                    else:
                        time.sleep(self.pause * 4 * attempt)
        return ok_any
