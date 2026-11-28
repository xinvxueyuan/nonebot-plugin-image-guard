"""超管命令：引用图片消息，添加 / 删除 / 查看匹配规则。

四个子命令（``守卫`` 是默认命令名，可由 IMAGE_GUARD_CMD 改）：

- ``添加 [备注]``：把被引用消息里的图登记为需撤回；
- ``删除``：删除与被引用图匹配的规则（多条相似时拒绝猜）；
- ``列表``：列出本群规则；
- ``状态``：打印当前阈值。

两个必须记住的细节：
- NoneBot2 的 ``config.superusers`` 是 ``set[str]``，只能按字符串比；
- 事件里的 ``event.reply`` 只有 ``message_id``，段内容必须用 ``get_msg`` 再取一次。
"""

from __future__ import annotations

import logging
import sqlite3

from nonebot import get_driver, on_command
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, Message, MessageSegment
from nonebot.params import CommandArg

from . import fetch, matcher, store
from .config import plugin_config
from .fingerprint import FrameSet, frames_from_bytes

logger = logging.getLogger("nonebot_plugin_image_guard")

_IMAGE_SEGMENTS = ("image", "mface")

# priority 必须小于 handle.py 的 5：否则「引用图片 + 发命令」会先被撤回逻辑处理
_guard_cmd = on_command(plugin_config.image_guard_cmd, priority=3, block=True)


def _is_superuser(event: GroupMessageEvent) -> bool:
    """NoneBot2 的 superusers 是 set[str]，必须按字符串比。"""
    superusers = get_driver().config.superusers or set()
    return str(event.user_id) in superusers


def _message_from_raw(raw: object) -> Message:
    """把 get_msg 返回的 ``message`` 字段转成 Message。

    OneBot 的 get_msg 给的是段数组（``list[dict]``），而 nonebot 2.5 的
    ``Message(list[dict])`` 会抛 ``ValueError: Unexpected type: dict``，
    所以这里逐段转成 ``MessageSegment``；字符串则原样交给 Message。
    """
    if isinstance(raw, Message):
        return raw
    if isinstance(raw, str):
        return Message(raw)
    segments: list[MessageSegment] = []
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, MessageSegment):
                segments.append(item)
            elif isinstance(item, dict):
                seg_type = item.get("type")
                data = item.get("data")
                if isinstance(seg_type, str):
                    segments.append(
                        MessageSegment(
                            seg_type,
                            dict(data) if isinstance(data, dict) else {},
                        ),
                    )
    return Message(segments)


async def _replied_image_bytes(bot: Bot, event: GroupMessageEvent) -> bytes | None:
    """取被引用消息里的第一张图；没有引用 / 不是图片返回 None。"""
    if event.reply is None:
        return None
    try:
        info = await bot.get_msg(message_id=event.reply.message_id)
    except Exception as exc:
        logger.warning(f"取被引用消息失败: {exc!r}")
        return None
    for seg in _message_from_raw(info.get("message")):
        if seg.type not in _IMAGE_SEGMENTS:
            continue
        url = await fetch.resolve_image_url(bot, seg)
        if url is None:
            continue
        return await fetch.download_image(
            url,
            max_bytes=plugin_config.image_guard_max_bytes,
            timeout=plugin_config.image_guard_timeout_seconds,
        )
    return None


async def _replied_frameset(
    bot: Bot,
    event: GroupMessageEvent,
) -> FrameSet | None:
    data = await _replied_image_bytes(bot, event)
    if data is None:
        return None
    return frames_from_bytes(
        data,
        max_pixels=plugin_config.image_guard_max_pixels,
        max_frames=plugin_config.image_guard_max_frames,
    )


@_guard_cmd.handle()
async def _dispatch(
    bot: Bot,
    event: GroupMessageEvent,
    args: Message = CommandArg(),  # noqa: B008  nonebot 的依赖注入惯例
) -> None:
    cmd = plugin_config.image_guard_cmd
    if not _is_superuser(event):
        await _guard_cmd.finish("仅超级用户可用")
    if event.group_id not in plugin_config.image_guard_groups:
        await _guard_cmd.finish("本群未启用图片守卫（IMAGE_GUARD_GROUPS 里没有它）")

    words = args.extract_plain_text().strip().split(maxsplit=1)
    head = words[0] if words else ""
    note = words[1].strip() if len(words) > 1 else ""

    if head == "添加":
        fs = await _replied_frameset(bot, event)
        if fs is None:
            await _guard_cmd.finish("请引用一条含图片的消息再添加")
        guard_id = store.add_guard(
            group_id=event.group_id,
            fs=fs,
            note=note,
            created_by=event.user_id,
        )
        if guard_id is None:
            await _guard_cmd.finish("这张图已经在守了")
        await _guard_cmd.finish(
            f"已添加规则 #{guard_id}"
            f"（{fs.width}x{fs.height}，抽检 {len(fs.frames)} 帧）",
        )

    if head == "删除":
        fs = await _replied_frameset(bot, event)
        if fs is None:
            await _guard_cmd.finish("请引用一条含图片的消息再删除")
        cfg = matcher.config_from_plugin()
        hits = [
            row
            for row in store.list_guards(event.group_id)
            if matcher.match(store.frame_set_of(row), fs, cfg)
        ]
        if not hits:
            await _guard_cmd.finish("没找到与该图匹配的规则")
        if len(hits) > 1:
            ids = "、".join(f"#{int(row['id'])}" for row in hits)
            await _guard_cmd.finish(
                f"匹配到多条规则（{ids}），请先用「{cmd} 列表」核对再删",
            )
        target: sqlite3.Row = hits[0]
        target_id = int(target["id"])
        removed = store.delete_guard(target_id, group_id=event.group_id)
        await _guard_cmd.finish(
            f"已删除规则 #{target_id}" if removed else "删除失败（规则可能已不存在）",
        )

    if head == "列表":
        rows = store.list_guards(event.group_id)
        if not rows:
            await _guard_cmd.finish(f"本群还没有任何规则，引用图片发「{cmd} 添加」即可")
        lines = [
            (
                f"#{int(row['id'])} {int(row['width'])}x{int(row['height'])}"
                f" {int(row['bytes_len'])}B {int(row['frame_count'])}帧"
                f" {row['note']}"
            ).rstrip()
            for row in rows
        ]
        await _guard_cmd.finish("\n".join(lines))

    if head == "状态":
        cfg = matcher.config_from_plugin()
        await _guard_cmd.finish(
            f"汉明≤{cfg.ham_max} 像素≥{cfg.pixel_min} 宽高比≤{cfg.aspect_tol}"
            f" 体积≤{cfg.size_tol} 总分≥{cfg.score_min}"
            f" 覆盖率≥{cfg.min_frame_coverage}"
            f" 抽帧≤{plugin_config.image_guard_max_frames}"
            f" 权重=hash{cfg.weights['hash']}/pixel{cfg.weights['pixel']}"
            f"/size{cfg.weights['size']}/aspect{cfg.weights['aspect']}"
            f" 群={sorted(plugin_config.image_guard_groups)}",
        )

    await _guard_cmd.finish(
        f"用法：{cmd} 添加 [备注] / {cmd} 删除 / {cmd} 列表 / {cmd} 状态"
        "（添加与删除需先引用一条图片消息）",
    )
