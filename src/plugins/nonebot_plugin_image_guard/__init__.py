"""群图片/表情包守卫插件。"""

from nonebot import get_driver, require
from nonebot.plugin import PluginMetadata

from .config import Config

require("nonebot_plugin_localstore")

__plugin_meta__ = PluginMetadata(
    name="图片守卫",
    description="按指纹自动撤回指定群里的指定图片/表情包",
    usage=(
        "引用一条图片消息后发送：\n"
        "  守卫 添加 [备注]    把该图登记为需撤回\n"
        "  守卫 删除          删除与该图匹配的规则\n"
        "  守卫 列表          查看本群已登记规则\n"
        "  守卫 状态          查看当前匹配阈值"
    ),
    type="application",
    homepage="https://github.com/xinvxueyuan/nonebot-plugin-image-guard",
    config=Config,
    supported_adapters={"nonebot.adapters.onebot.v11"},
)

from . import commands, handle, store  # noqa: E402,F401  必须导入才会注册 matcher


@get_driver().on_startup
async def _startup() -> None:
    """建库（幂等）。数据目录由 localstore 提供。"""
    from nonebot_plugin_localstore import get_plugin_data_dir

    store.init(get_plugin_data_dir() / "guard.sqlite3")
