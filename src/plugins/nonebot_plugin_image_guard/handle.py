"""事件层：命中的图片消息自动撤回。

三层闸门按成本从低到高排列，任何一层不满足就立刻返回：
1. 群不在白名单（纯内存判断）；
2. 本群没有规则（一次带索引的查询）；
3. 消息里没有 image / mface 段（不下载、不算指纹）。

撤回失败（机器人不是管理员、消息超过 2 分钟）只记 warning：漏撤一张图
远好过把事件处理打挂，影响群里其他插件。
"""

from __future__ import annotations

import logging
import sqlite3

from nonebot import on_message
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, MessageSegment

from . import fetch, matcher, store
from .config import plugin_config
from .fingerprint import FrameSet, frames_from_bytes

logger = logging.getLogger("nonebot_plugin_image_guard")

# block=False：撤回是一次旁路动作，不该吃掉其他插件对同一条消息的响应
_guard = on_message(priority=5, block=False)

_IMAGE_SEGMENTS = ("image", "mface")


def _enabled(group_id: int) -> bool:
    return group_id in plugin_config.image_guard_groups


async def _frameset_of(bot: Bot, seg: MessageSegment) -> FrameSet | None:
    """取图 + 算指纹；任何一步拿不到就返回 None（跳过这一张）。"""
    url = await fetch.resolve_image_url(bot, seg)
    if url is None:
        return None
    data = await fetch.download_image(
        url,
        max_bytes=plugin_config.image_guard_max_bytes,
        timeout=plugin_config.image_guard_timeout_seconds,
    )
    if data is None:
        return None
    return frames_from_bytes(
        data,
        max_pixels=plugin_config.image_guard_max_pixels,
        max_frames=plugin_config.image_guard_max_frames,
    )


def _best_match(
    guards: list[sqlite3.Row],
    incoming: FrameSet,
    cfg: matcher.MatchConfig,
) -> tuple[int, matcher.MatchResult] | None:
    """本群规则里取分数最高的一条；没有命中返回 None。"""
    best: tuple[int, matcher.MatchResult] | None = None
    for row in guards:
        result = matcher.evaluate(store.frame_set_of(row), incoming, cfg)
        if not result.matched:
            continue
        if best is None or result.score > best[1].score:
            best = (int(row["id"]), result)
    return best


async def _recall(bot: Bot, event: GroupMessageEvent) -> None:
    """撤回；失败只 warning（无管理员权限 / 超过 2 分钟都走这里）。"""
    try:
        await bot.delete_msg(message_id=event.message_id)
    except Exception as exc:
        logger.warning(f"撤回失败（可能不是管理员或已超过 2 分钟）: {exc!r}")


@_guard.handle()
async def _check_image(bot: Bot, event: GroupMessageEvent) -> None:
    if not _enabled(event.group_id):
        return
    if not store.has_guards(event.group_id):
        return
    segments = [seg for seg in event.get_message() if seg.type in _IMAGE_SEGMENTS]
    if not segments:
        return

    cfg = matcher.config_from_plugin()
    guards = store.list_guards(event.group_id)
    for seg in segments:
        incoming = await _frameset_of(bot, seg)
        if incoming is None:
            continue
        hit = _best_match(guards, incoming, cfg)
        if hit is None:
            continue
        guard_id, result = hit
        await _recall(bot, event)
        store.log_recall(
            group_id=event.group_id,
            user_id=event.user_id,
            message_id=event.message_id,
            guard_id=guard_id,
            score=result.score,
            coverage=result.coverage,
        )
        await _guard.finish()
        return
