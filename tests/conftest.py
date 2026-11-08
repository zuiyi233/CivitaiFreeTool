"""测试隔离：合并落盘线程按需启动，但测试之间必须停掉。

后台线程会动态读取 config.TASKS_PATH；上一个用例的线程若在下一个用例把路径
patch 到新临时目录后才醒来，就会写进别人的数据目录并导致清理失败。
"""
import pytest

import downloader


@pytest.fixture(autouse=True)
def _stop_background_persisters():
    downloader.Downloader.close_all()
    yield
    downloader.Downloader.close_all()
