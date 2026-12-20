"""
财务原始科目的衍生指标（研究轨，docs/data.md 2.11）

输入是 data/store_finstmt.load(...) 的返回（index=报告期，按报告期升序）。
所有函数都不修改输入；缺上一季累计值时返回 NaN，不做跨年或跨缺口硬减。
"""
import numpy as np
import pandas as pd
from typing import Optional


def single_quarter(ytd: pd.Series) -> pd.Series:
    """累计值 → 单季值。

    一季度直接取累计值；其余季度 = 本期累计 − 同一会计年度内上一季度累计。
    上一季度缺失（停牌、延期披露、数据缺口）时为 NaN——不能拿更早的季度硬减。
    """
    s = pd.to_numeric(pd.Series(ytd), errors="coerce").sort_index().astype(float)
    out = pd.Series(np.nan, index=s.index)
    prev = None
    for ts, v in s.items():
        if ts.month == 3 or prev is None or prev[0].year != ts.year:
            out.loc[ts] = v if ts.month == 3 else np.nan
        else:
            expected_month = ts.month - 3
            if prev[0].month == expected_month:           # 紧邻的上一季度
                out.loc[ts] = v - prev[1]
        prev = (ts, v)
    return out


def capex_to_revenue(cashflow: pd.DataFrame, income: Optional[pd.DataFrame] = None) -> pd.Series:
    """资本开支率 = 购建固定资产等支付的现金 / 营业总收入（同为累计口径，可直接相除）。

    有季节性：应比较同期或滚动四季，不要跨季度直接比。营收为 0 或缺失时返回 NaN。
    """
    capex = pd.to_numeric(cashflow["c_pay_acq_const_fiolta"], errors="coerce")
    rev = pd.to_numeric(cashflow["total_revenue"], errors="coerce") if income is None \
        else pd.to_numeric(income["total_revenue"], errors="coerce")
    rev = rev.reindex(capex.index)
    return (capex / rev).where(rev > 0).astype(float)


def free_cashflow(cashflow: pd.DataFrame) -> pd.Series:
    """自由现金流 = 经营活动现金流净额 − 资本开支（累计口径）。"""
    cfo = pd.to_numeric(cashflow["n_cashflow_act"], errors="coerce")
    capex = pd.to_numeric(cashflow["c_pay_acq_const_fiolta"], errors="coerce")
    return (cfo - capex).astype(float)
