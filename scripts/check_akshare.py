#!/usr/bin/env python3
"""AKShare 接口兼容自检 —— 供 scripts/update_daily.sh 启动预检调用。

用法：
    python scripts/check_akshare.py            # 只注入别名并打印状态
    python scripts/check_akshare.py --check   # 额外扫描全项目 ak.* 调用并校验

上游 AKShare 改名（如 1.20.44~46 批量更名）后，业务代码里的旧接口名会抛
AttributeError，而多数调用点被 try/except 吞掉、只打 warning，导致数据静默
停更。本脚本在每日更新启动前显式校验，失效则以退出码 1 阻断整轮更新，
避免「跑了 4 小时、其实一个域都没更新」的假成功。

兼容映射统一维护在 data/ak_compat.py，本脚本不重复定义。
"""

import sys
from pathlib import Path

# 保证从任意工作目录直接调用也能 import data 包
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from data import ak_compat  # noqa: E402  (data/__init__ 会自动 install)


if __name__ == "__main__":
    sys.exit(ak_compat.main(sys.argv[1:]))
