"""pytest 全局初始化。

`__init__.py` 是 NoneBot 插件入口；driver 未初始化时读配置会抛
`ValueError: NoneBot has not been initialized.`，而 conftest 最先被导入。
"""

from __future__ import annotations

import importlib.util
import os
from collections.abc import Iterator

import nonebot
import pytest
from nonebot.adapters.onebot.v11 import Adapter

os.environ.setdefault("COMMAND_START", '["", "/"]')

nonebot.init(driver="~none", log_level="WARNING")
nonebot.get_driver().register_adapter(Adapter)


@pytest.fixture(autouse=True)
def _isolate_store(tmp_path) -> Iterator[None]:
    """每个用例独立的 sqlite；store 尚未实现时（早期 Task）自动跳过。"""
    if importlib.util.find_spec("nonebot_plugin_image_guard.store") is None:
        yield
        return
    from nonebot_plugin_image_guard import store

    store.init(tmp_path / "guard.sqlite3")
    yield
