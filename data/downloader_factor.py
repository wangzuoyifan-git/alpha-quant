"""
factor 域下载器（实际为「因子计算器」）

factor 域专用于计算型因子（动量/价值/质量等衍生值）。因子不是下载来的，是从行情/财务数据
计算出来的，沿用域框架的命名。

- 因子定义：data/factor_spec.py 的 FACTOR_SPECS
- 存储契约：data/store_factor.py（横截面宽表，单元格 upsert）
- 加载基座：research.panel.load_panel
- 上线门槛：research/factor_eval.py（评估口须先通过 --selftest）

init_db(start)   全量计算并 replace()
update_db()      全量重算，把最新已存日期之后的行 upsert 进去
                 （因子在 t 的值只取决于 ≤ t 的数据，已存行不会变化）

任一步失败直接抛出异常，不吞错——调用方（update-all 的 _run）会记录日志。
"""
from __future__ import annotations

import logging
from typing import Iterable

import pandas as pd

import data.store_factor as store_factor
from data.factor_spec import FACTOR_SPECS, FactorSpec, REQUIRED_FIELDS

logger = logging.getLogger(__name__)


def _log(msg: str):
    from datetime import datetime
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)
    logger.info(msg)


class FactorDownloader:
    def __init__(self, specs: Iterable[FactorSpec] | None = None):
        self.specs = {s.name: s for s in (specs or FACTOR_SPECS.values())}

    def _load(self, start: str):
        from research.panel import load_panel
        _log(f"加载行情面板（start={start}）...")
        return load_panel(start=start, end=None, fields=REQUIRED_FIELDS)

    def init_db(self, start: str = "2024-01-02") -> None:
        """全量计算所有注册因子并落盘（整表替换）。"""
        panel = self._load(start)
        for name, spec in self.specs.items():
            df = spec.func(panel)
            store_factor.replace(name, df)
            cov = float(df.notna().mean().mean())
            _log(f"factor/{name} 已生成: {df.shape[0]} 日 x {df.shape[1]} 标的, 平均覆盖 {cov:.1%} ({spec.description})")

    def update_db(self, start: str = "2024-01-02") -> None:
        """增量更新：全量重算后只写入已存最新日期之后的行。"""
        last = {name: store_factor.last_date(name) for name in self.specs}
        missing = [n for n, d in last.items() if d is None]
        if missing:
            _log(f"factor 域缺少 {len(missing)} 个因子（{', '.join(missing[:5])}...），转为全量初始化")
            self.init_db(start)
            return

        panel = self._load(start)
        latest = panel.dates[-1]
        written = 0
        for name, spec in self.specs.items():
            last_ts = pd.Timestamp(last[name])
            if last_ts >= latest:
                continue
            df = spec.func(panel)
            new = df.loc[df.index > last_ts]
            if new.empty:
                continue
            store_factor.save(name, new)
            written += 1
            _log(f"factor/{name} 增量 {len(new)} 日（至 {latest.date()}）")
        if written == 0:
            _log(f"factor 域已是最新（{latest.date()}），无需更新")
