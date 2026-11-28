"""commands.py：超管引用图片增删规则、列表与状态。"""

from __future__ import annotations

import contextlib
import io
import random
from typing import Any

import pytest
from nonebot import get_driver
from nonebot.adapters.onebot.v11 import GroupMessageEvent, Message, MessageSegment
from nonebot.adapters.onebot.v11.event import Reply, Sender
from nonebot.exception import FinishedException
from nonebot_plugin_image_guard import commands, fetch, handle, store
from nonebot_plugin_image_guard.config import plugin_config
from nonebot_plugin_image_guard.fingerprint import frames_from_bytes
from PIL import Image

GROUP_A = 111111
GROUP_B = 222222
SUPERUSER = 4242
OUTSIDER = 9999
REPLY_ID = 9001


def png(seed: int, *, compress_level: int = 6) -> bytes:
    """确定性噪声图；compress_level 不同 -> 字节不同、像素完全一样。"""
    rnd = random.Random(seed)
    img = Image.new("RGB", (64, 64))
    img.putdata([(rnd.randrange(256),) * 3 for _ in range(64 * 64)])
    buf = io.BytesIO()
    img.save(buf, format="PNG", compress_level=compress_level)
    return buf.getvalue()


def register(data: bytes, *, group_id: int = GROUP_A, note: str = "") -> int:
    fs = frames_from_bytes(data)
    assert fs is not None
    guard_id = store.add_guard(group_id=group_id, fs=fs, note=note, created_by=1)
    assert guard_id is not None
    return guard_id


def reply_raw(*urls: str, seg_type: str = "image") -> list[dict[str, Any]]:
    return [{"type": seg_type, "data": {"url": url, "file": "a.image"}} for url in urls]


class FakeBot:
    """只实现命令路径用到的 get_msg。"""

    def __init__(self, raw: list[dict[str, Any]] | str | None = None) -> None:
        self.raw = raw
        self.get_msg_calls: list[int] = []

    async def get_msg(self, *, message_id: int) -> dict[str, Any]:
        self.get_msg_calls.append(message_id)
        return {"message": self.raw if self.raw is not None else []}


def command_event(
    *,
    group_id: int = GROUP_A,
    user_id: int = SUPERUSER,
    text: str = "守卫 添加",
    reply_id: int | None = REPLY_ID,
) -> GroupMessageEvent:
    reply = None
    if reply_id is not None:
        reply = Reply(
            time=1,
            message_type="group",
            message_id=reply_id,
            real_id=reply_id,
            sender=Sender(user_id=1, nickname="发图人", role="member"),
            message=Message("图"),
        )
    return GroupMessageEvent(
        time=1,
        self_id=1,
        post_type="message",
        sub_type="normal",
        user_id=user_id,
        message_id=777,
        message_type="group",
        message=[MessageSegment.text(text)],
        raw_message=text,
        font=0,
        sender=Sender(user_id=user_id, nickname="测试", role="member"),
        group_id=group_id,
        reply=reply,
    )


class Replier:
    """记录 Matcher.finish() 想说的话（test 环境没有 current_bot 上下文）。"""

    def __init__(self) -> None:
        self.messages: list[str] = []

    async def send(self, message: object, **_: object) -> None:
        self.messages.append(str(message))

    def last(self) -> str:
        assert self.messages, "没有任何回复"
        return self.messages[-1]


@pytest.fixture(autouse=True)
def _superuser(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_driver().config, "superusers", {str(SUPERUSER)})


@pytest.fixture(autouse=True)
def _enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plugin_config, "image_guard_groups", {GROUP_A, GROUP_B})


@pytest.fixture
def replier(monkeypatch: pytest.MonkeyPatch) -> Replier:
    rec = Replier()
    monkeypatch.setattr(commands._guard_cmd, "send", rec.send)
    return rec


def serve(monkeypatch: pytest.MonkeyPatch, data: bytes) -> None:
    async def fake_download(url: str, **kwargs: float) -> bytes:
        return data

    monkeypatch.setattr(fetch, "download_image", fake_download)


async def run_cmd(
    bot: FakeBot,
    event: GroupMessageEvent,
    full: str,
    replier: Replier,
) -> None:
    """模拟命令管线：CommandArg 只拿到命令名之后的文本。"""
    arg = full[len(plugin_config.image_guard_cmd) :].strip()
    with contextlib.suppress(FinishedException):
        await commands._dispatch(bot, event, Message(arg))  # type: ignore[arg-type]


async def test_non_superuser_cannot_add(
    monkeypatch: pytest.MonkeyPatch,
    replier: Replier,
) -> None:
    serve(monkeypatch, png(1))
    bot = FakeBot(reply_raw("https://example.test/a.png"))

    await run_cmd(
        bot,
        command_event(user_id=OUTSIDER, text="守卫 添加"),
        "守卫 添加",
        replier,
    )

    assert "仅超级用户" in replier.last()
    assert store.has_guards(GROUP_A) is False
    assert bot.get_msg_calls == []


async def test_superuser_without_reply_is_told_to_quote(replier: Replier) -> None:
    bot = FakeBot(reply_raw("https://example.test/a.png"))

    await run_cmd(bot, command_event(reply_id=None), "守卫 添加", replier)

    assert "请引用" in replier.last()
    assert store.has_guards(GROUP_A) is False


async def test_add_same_image_twice_says_already_guarded(
    monkeypatch: pytest.MonkeyPatch,
    replier: Replier,
) -> None:
    serve(monkeypatch, png(1))
    bot = FakeBot(reply_raw("https://example.test/a.png"))

    await run_cmd(bot, command_event(text="守卫 添加 A"), "守卫 添加 A", replier)
    assert "已添加" in replier.last()
    assert len(store.list_guards(GROUP_A)) == 1

    await run_cmd(bot, command_event(text="守卫 添加 A"), "守卫 添加 A", replier)
    assert "已经在守了" in replier.last()
    assert len(store.list_guards(GROUP_A)) == 1


async def test_add_uses_reply_message_id(
    monkeypatch: pytest.MonkeyPatch,
    replier: Replier,
) -> None:
    serve(monkeypatch, png(2))
    bot = FakeBot(reply_raw("https://example.test/a.png"))

    await run_cmd(bot, command_event(text="守卫 添加 备注"), "守卫 添加 备注", replier)

    assert bot.get_msg_calls == [REPLY_ID]
    row = store.list_guards(GROUP_A)[0]
    assert row["note"] == "备注"


async def test_delete_by_same_image(
    monkeypatch: pytest.MonkeyPatch,
    replier: Replier,
) -> None:
    register(png(3), note="待删")
    serve(monkeypatch, png(3))
    bot = FakeBot(reply_raw("https://example.test/a.png"))

    await run_cmd(bot, command_event(text="守卫 删除"), "守卫 删除", replier)

    assert "已删除" in replier.last()
    assert store.has_guards(GROUP_A) is False


async def test_delete_unknown_image_does_not_touch_rules(
    monkeypatch: pytest.MonkeyPatch,
    replier: Replier,
) -> None:
    register(png(4), note="保留")
    serve(monkeypatch, png(5))
    bot = FakeBot(reply_raw("https://example.test/a.png"))

    await run_cmd(bot, command_event(text="守卫 删除"), "守卫 删除", replier)

    assert "没找到" in replier.last()
    assert len(store.list_guards(GROUP_A)) == 1


async def test_delete_refuses_when_multiple_rules_match(
    monkeypatch: pytest.MonkeyPatch,
    replier: Replier,
) -> None:
    """同一张图登记了两种编码（像素一样、字节不同）时不能猜。"""
    register(png(6, compress_level=1))
    register(png(6, compress_level=9))
    serve(monkeypatch, png(6))
    bot = FakeBot(reply_raw("https://example.test/a.png"))

    await run_cmd(bot, command_event(text="守卫 删除"), "守卫 删除", replier)

    assert "多条" in replier.last()
    assert len(store.list_guards(GROUP_A)) == 2


async def test_delete_is_group_scoped(
    monkeypatch: pytest.MonkeyPatch,
    replier: Replier,
) -> None:
    register(png(7), group_id=GROUP_A, note="A群")
    register(png(7), group_id=GROUP_B, note="B群")
    serve(monkeypatch, png(7))
    bot = FakeBot(reply_raw("https://example.test/a.png"))

    await run_cmd(bot, command_event(text="守卫 删除"), "守卫 删除", replier)

    assert store.has_guards(GROUP_A) is False
    rows = store.list_guards(GROUP_B)
    assert len(rows) == 1
    assert store.frame_set_of(rows[0]).frames, "B 群规则的帧不能被人删掉"


async def test_list_empty_group(replier: Replier) -> None:
    await run_cmd(FakeBot(), command_event(text="守卫 列表"), "守卫 列表", replier)

    assert "还没有" in replier.last()


async def test_list_shows_id_and_note(replier: Replier) -> None:
    guard_id = register(png(8), note="书友群表情")

    await run_cmd(FakeBot(), command_event(text="守卫 列表"), "守卫 列表", replier)

    line = replier.last()
    assert f"#{guard_id}" in line
    assert "书友群表情" in line


async def test_status_prints_thresholds(replier: Replier) -> None:
    await run_cmd(FakeBot(), command_event(text="守卫 状态"), "守卫 状态", replier)

    line = replier.last()
    assert "汉明" in line
    assert str(plugin_config.image_guard_ham_max) in line
    assert "权重" in line
    assert str(plugin_config.image_guard_w_hash) in line


async def test_unknown_subcommand_prints_usage(replier: Replier) -> None:
    await run_cmd(FakeBot(), command_event(text="守卫 打酱油"), "守卫 打酱油", replier)

    assert "用法" in replier.last()


async def test_group_not_enabled_is_refused(
    monkeypatch: pytest.MonkeyPatch,
    replier: Replier,
) -> None:
    monkeypatch.setattr(plugin_config, "image_guard_groups", set())
    bot = FakeBot(reply_raw("https://example.test/a.png"))

    await run_cmd(bot, command_event(text="守卫 添加"), "守卫 添加", replier)

    assert "未启用" in replier.last()
    assert store.has_guards(GROUP_A) is False
    assert bot.get_msg_calls == []


def test_command_priority_is_above_handle() -> None:
    """命令必须比 handle 先跑，否则「引用图片 + 发命令」会被撤回逻辑截胡。"""
    assert commands._guard_cmd.priority == 3
    assert commands._guard_cmd.priority < handle._guard.priority
