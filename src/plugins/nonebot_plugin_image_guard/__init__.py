"""群图片/表情包守卫插件。"""

from nonebot.plugin import PluginMetadata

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
    supported_adapters={"nonebot.adapters.onebot.v11"},
)
