# 数据层包初始化
# AKShare 上游接口名会随版本改名；导入数据层时先注入兼容别名，
# 保证 downloader_*.py 里的历史调用点在新/旧 akshare 上都能跑。
# 详见 data/ak_compat.py；自检命令：python -m data.ak_compat --check
from . import ak_compat as _ak_compat
_ak_compat.install()

from .fetcher import DataFetcher

__all__ = ["DataFetcher"]
