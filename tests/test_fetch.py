"""fetch.py 的行为测试：URL 解析、get_image 兜底、受限下载与缓存。

所有下载测试都走 httpx.MockTransport —— 一条真实网络请求都不发。
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

import httpx
import pytest
from nonebot.adapters.onebot.v11 import MessageSegment
from nonebot_plugin_image_guard import fetch

PNG_URL = "https://cdn.example.com/a.png"
GIF_URL = "https://gxh.vip.qq.com/club/item/parcel/item/ab/abcdef/raw300.gif"


@pytest.fixture(autouse=True)
def _clean_cache() -> Iterator[None]:
    fetch.clear_cache()
    yield
    fetch.clear_cache()


class FakeBot:
    """只实现 get_image 的假 bot；记录调用次数与参数。"""

    def __init__(
        self,
        result: object = None,
        *,
        error: Exception | None = None,
    ) -> None:
        self.result = result
        self.error = error
        self.calls: list[dict[str, Any]] = []

    async def get_image(self, **kwargs: object) -> object:
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return self.result


def _mock(
    monkeypatch: pytest.MonkeyPatch,
    handler: Callable[[httpx.Request], httpx.Response],
) -> None:
    monkeypatch.setattr(fetch, "_transport", httpx.MockTransport(handler))


# ---------------------------------------------------------------- segment url


def test_segment_image_url_returns_url() -> None:
    assert fetch.segment_image_url({"url": PNG_URL}) == PNG_URL


def test_segment_image_url_accepts_http_file() -> None:
    assert fetch.segment_image_url({"file": "http://cdn.example.com/b.jpg"}) == (
        "http://cdn.example.com/b.jpg"
    )


def test_segment_image_url_rejects_local_file() -> None:
    assert fetch.segment_image_url({"file": "abc.image"}) is None
    assert fetch.segment_image_url({}) is None
    assert fetch.segment_image_url({"url": ""}) is None


def test_segment_image_url_mface_gif() -> None:
    data = {"url": GIF_URL, "emoji_id": "abcdef", "summary": "[表情]"}
    assert fetch.segment_image_url(data) == GIF_URL


def test_segment_image_url_rejects_empty_emoji_path() -> None:
    # emojiId 为空时 LLBot 会拼出 .../item//raw300.gif，这种畸形 URL 必须跳过
    broken = "https://gxh.vip.qq.com/club/item/parcel/item//raw300.gif"
    assert fetch.segment_image_url({"url": broken, "emoji_id": ""}) is None


# ---------------------------------------------------------------- resolve url


async def test_resolve_image_url_uses_segment_url_without_bot_call() -> None:
    bot = FakeBot({"url": "https://cdn.example.com/unused.png"})
    seg = MessageSegment("image", {"file": "a.image", "url": PNG_URL})
    assert await fetch.resolve_image_url(bot, seg) == PNG_URL
    assert bot.calls == []


async def test_resolve_image_url_falls_back_to_get_image() -> None:
    bot = FakeBot({"url": "https://cdn.example.com/fallback.png"})
    seg = MessageSegment("image", {"file": "abc.image"})
    assert await fetch.resolve_image_url(bot, seg) == (
        "https://cdn.example.com/fallback.png"
    )
    assert len(bot.calls) == 1
    assert bot.calls[0] == {"file": "abc.image"}


async def test_resolve_image_url_swallows_get_image_error() -> None:
    bot = FakeBot(error=RuntimeError("boom"))
    seg = MessageSegment("image", {"file": "abc.image"})
    assert await fetch.resolve_image_url(bot, seg) is None


async def test_resolve_image_url_returns_none_without_file() -> None:
    bot = FakeBot({"url": PNG_URL})
    assert await fetch.resolve_image_url(bot, MessageSegment("image", {})) is None
    assert bot.calls == []


async def test_resolve_image_url_returns_none_when_get_image_has_no_url() -> None:
    bot = FakeBot({"file": "abc.image"})
    seg = MessageSegment("image", {"file": "abc.image"})
    assert await fetch.resolve_image_url(bot, seg) is None


# ------------------------------------------------------------------- download


async def test_download_image_returns_bytes(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url == httpx.URL(PNG_URL)
        return httpx.Response(200, content=b"png-bytes")

    _mock(monkeypatch, handler)
    data = await fetch.download_image(PNG_URL, max_bytes=1024, timeout=1.0)
    assert data == b"png-bytes"


async def test_download_image_rejects_oversized_content_length(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"x" * 200)

    _mock(monkeypatch, handler)
    assert await fetch.download_image(PNG_URL, max_bytes=100, timeout=1.0) is None


async def test_download_image_rejects_oversized_stream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 没有 Content-Length：只能边读边数，超限立刻中止
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=iter([b"x" * 16] * 32))

    _mock(monkeypatch, handler)
    assert await fetch.download_image(PNG_URL, max_bytes=100, timeout=1.0) is None


async def test_download_image_caches_by_url(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, content=b"cached")

    _mock(monkeypatch, handler)
    first = await fetch.download_image(PNG_URL, max_bytes=1024, timeout=1.0)
    second = await fetch.download_image(PNG_URL, max_bytes=1024, timeout=1.0)
    assert first == second == b"cached"
    assert len(seen) == 1


async def test_download_image_follows_redirects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if request.url.path == "/club/item/parcel/item/ab/abcdef/raw300.gif":
            return httpx.Response(
                302,
                headers={"Location": "https://cdn.example.com/real.gif"},
            )
        return httpx.Response(200, content=b"gif-bytes")

    _mock(monkeypatch, handler)
    assert (
        await fetch.download_image(GIF_URL, max_bytes=1024, timeout=1.0) == b"gif-bytes"
    )
    assert seen == ["/club/item/parcel/item/ab/abcdef/raw300.gif", "/real.gif"]


async def test_download_image_returns_none_on_network_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom", request=request)

    _mock(monkeypatch, handler)
    assert await fetch.download_image(PNG_URL, max_bytes=1024, timeout=1.0) is None


async def test_download_image_returns_none_on_http_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404)

    _mock(monkeypatch, handler)
    assert await fetch.download_image(PNG_URL, max_bytes=1024, timeout=1.0) is None


async def test_download_image_returns_none_for_empty_body(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"")

    _mock(monkeypatch, handler)
    assert await fetch.download_image(PNG_URL, max_bytes=1024, timeout=1.0) is None
