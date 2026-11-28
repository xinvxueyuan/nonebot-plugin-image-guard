"""handle.py：三层闸门、命中撤回与失败兜底。"""

from __future__ import annotations

import contextlib
import io
import random

import pytest
from nonebot.adapters.onebot.v11 import GroupMessageEvent, MessageSegment
from nonebot.adapters.onebot.v11.event import Sender
from nonebot.exception import FinishedException
from nonebot_plugin_image_guard import fetch, handle, store
from nonebot_plugin_image_guard.config import plugin_config
from nonebot_plugin_image_guard.fingerprint import frames_from_bytes
from PIL import Image

GROUP = 1094538078


def png(seed: int, *, size: tuple[int, int] = (64, 64)) -> bytes:
    """造一张确定性的噪声图（噪声保证不会被判成 flat 纯色图）。"""
    rnd = random.Random(seed)
    img = Image.new("RGB", size)
    img.putdata([(rnd.randrange(256),) * 3 for _ in range(size[0] * size[1])])
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def register(data: bytes, *, group_id: int = GROUP, note: str = "") -> int:
    fs = frames_from_bytes(data)
    assert fs is not None
    guard_id = store.add_guard(group_id=group_id, fs=fs, note=note, created_by=1)
    assert guard_id is not None
    return guard_id


def image_event(
    *,
    group_id: int = GROUP,
    urls: tuple[str, ...] = ("https://example.test/a.png",),
    seg_type: str = "image",
) -> GroupMessageEvent:
    return GroupMessageEvent(
        time=1,
        self_id=1,
        post_type="message",
        sub_type="normal",
        user_id=4242,
        message_id=777,
        message_type="group",
        message=[
            MessageSegment(seg_type, {"url": url, "file": "a.image"}) for url in urls
        ],
        raw_message="",
        font=0,
        sender=Sender(user_id=4242, nickname="测试", role="member"),
        group_id=group_id,
    )


class FakeBot:
    def __init__(self, *, fail_delete: bool = False) -> None:
        self.deleted: list[int] = []
        self.fail_delete = fail_delete

    async def delete_msg(self, *, message_id: int) -> None:
        if self.fail_delete:
            raise RuntimeError("机器人不是管理员")
        self.deleted.append(message_id)


def serve(
    monkeypatch: pytest.MonkeyPatch,
    data: bytes,
    calls: list[str] | None = None,
) -> None:
    """把 fetch.download_image 换成返回固定字节的假实现。"""

    async def fake_download(url: str, **kwargs: float) -> bytes:
        if calls is not None:
            calls.append(url)
        return data

    monkeypatch.setattr(fetch, "download_image", fake_download)


async def fire(bot: FakeBot, event: GroupMessageEvent) -> None:
    with contextlib.suppress(FinishedException):
        await handle._check_image(bot, event)  # type: ignore[arg-type]


@pytest.fixture(autouse=True)
def _enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plugin_config, "image_guard_groups", {GROUP})


async def test_group_not_whitelisted_never_downloads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """闸门 1：群不在白名单，即使本群有规则也不下载、不撤回。"""
    register(png(1), group_id=GROUP)
    monkeypatch.setattr(plugin_config, "image_guard_groups", set())
    calls: list[str] = []
    serve(monkeypatch, png(1), calls)
    bot = FakeBot()

    await fire(bot, image_event())

    assert calls == []
    assert bot.deleted == []
    assert store.recall_count(GROUP) == 0


async def test_group_without_rules_never_downloads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """闸门 2：白名单群但还没有任何规则 —— 一次索引查询后就该返回。"""
    calls: list[str] = []
    serve(monkeypatch, png(1), calls)
    bot = FakeBot()

    await fire(bot, image_event())

    assert calls == []
    assert bot.deleted == []


async def test_message_without_image_is_ignored(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """闸门 3：消息里没有 image / mface 段。"""
    register(png(1))
    calls: list[str] = []
    serve(monkeypatch, png(1), calls)
    bot = FakeBot()
    event = GroupMessageEvent(
        time=1,
        self_id=1,
        post_type="message",
        sub_type="normal",
        user_id=4242,
        message_id=777,
        message_type="group",
        message=[MessageSegment.text("纯文字")],
        raw_message="纯文字",
        font=0,
        sender=Sender(user_id=4242, nickname="测试", role="member"),
        group_id=GROUP,
    )

    await fire(bot, event)

    assert calls == []
    assert bot.deleted == []


async def test_same_image_is_recalled_and_logged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    register(png(1))
    serve(monkeypatch, png(1))
    bot = FakeBot()

    await fire(bot, image_event())

    assert bot.deleted == [777]
    assert store.recall_count(GROUP) == 1


async def test_different_image_is_not_recalled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    register(png(1))
    serve(monkeypatch, png(2))
    bot = FakeBot()

    await fire(bot, image_event())

    assert bot.deleted == []
    assert store.recall_count(GROUP) == 0


async def test_second_image_in_same_message_is_matched(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """一条消息带多张图时，只要其中一张命中就撤回（且只撤一次）。"""
    register(png(9))
    seen: list[str] = []
    data_by_url = {
        "https://example.test/other.png": png(3),
        "https://example.test/hit.png": png(9),
    }

    async def fake_download(url: str, **kwargs: float) -> bytes:
        seen.append(url)
        return data_by_url[url]

    monkeypatch.setattr(fetch, "download_image", fake_download)
    bot = FakeBot()

    await fire(
        bot,
        image_event(
            urls=(
                "https://example.test/other.png",
                "https://example.test/hit.png",
            ),
        ),
    )

    assert len(seen) == 2
    assert bot.deleted == [777]


async def test_mface_segment_behaves_like_image(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    register(png(4))
    serve(monkeypatch, png(4))
    bot = FakeBot()

    await fire(bot, image_event(seg_type="mface"))

    assert bot.deleted == [777]
    assert store.recall_count(GROUP) == 1


async def test_delete_failure_is_swallowed(monkeypatch: pytest.MonkeyPatch) -> None:
    """撤回失败（无管理员权限 / 超过 2 分钟）只 warning，不冒泡。"""
    register(png(5))
    serve(monkeypatch, png(5))
    bot = FakeBot(fail_delete=True)

    await fire(bot, image_event())

    assert bot.deleted == []
    assert store.recall_count(GROUP) == 1


async def test_segment_without_url_is_skipped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """段里既没有 url 也没有可换取的 file 时，不下载、不撤回。"""
    register(png(6))
    calls: list[str] = []
    serve(monkeypatch, png(6), calls)
    bot = FakeBot()
    event = image_event()
    event.message = type(event.message)([MessageSegment("image", {})])

    await fire(bot, event)

    assert calls == []
    assert bot.deleted == []


def test_matcher_runs_as_sidepath() -> None:
    """priority=5 且 block=False：撤回是旁路动作，不能吃掉别的插件。"""
    assert handle._guard.priority == 5
    assert handle._guard.block is False


async def test_download_uses_configured_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    """下载上限与超时走 plugin_config，不写死。"""
    register(png(7))
    seen: list[tuple[int, float]] = []

    async def fake_download(url: str, **kwargs: float) -> bytes:
        seen.append((int(kwargs["max_bytes"]), kwargs["timeout"]))
        return png(7)

    monkeypatch.setattr(plugin_config, "image_guard_max_bytes", 123456)
    monkeypatch.setattr(plugin_config, "image_guard_timeout_seconds", 7.5)
    monkeypatch.setattr(fetch, "download_image", fake_download)

    await fire(FakeBot(), image_event())

    assert seen == [(123456, 7.5)]
