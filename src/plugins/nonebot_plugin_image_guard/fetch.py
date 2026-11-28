"""把消息段变成图片字节：只做 URL 解析 + 受限下载 + 小缓存。

为什么这么小心：
- LLBot 的 image / mface 段都自带 url（见 README 的协议端实测），正常路径无需额外请求；
- 但有的协议端只给 file，得用 OneBot 的 get_image 动作换 url —— 该动作可能不存在，
  所以任何异常都吞掉返回 None：漏判一张图远好过把事件处理打挂；
- gxh.vip.qq.com 的图片路径会 302，必须 follow_redirects；
- 群图可能几百 MB，只看 Content-Length 不够（可能没有），必须流式边读边数。
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

logger = logging.getLogger("nonebot_plugin_image_guard")

#: 同一事件里多个 matcher 可能都要同一张图，缓存按 URL 存字节
_CACHE_MAX = 64
_cache: dict[str, bytes] = {}

#: 仅测试用：注入 httpx.MockTransport，生产环境保持 None
_transport: httpx.AsyncBaseTransport | None = None


def _looks_downloadable(value: str) -> bool:
    """http(s) 且路径里没有空段（emoji_id 为空时 LLBot 会拼出 `item//raw300.gif`）。"""
    if not value.startswith(("http://", "https://")):
        return False
    path = value.split("://", 1)[1].split("?", 1)[0].split("#", 1)[0]
    return "//" not in path


def segment_image_url(data: dict[str, Any]) -> str | None:
    """从图片段 data 里挑出可下载的 http(s) 地址；拿不到返回 None。

    LLBot 对 image 与 mface 两种段都会填 url；file 只在少数实现里是 URL，
    所以顺序是 url → file，且都必须以 http(s) 开头。
    """
    for key in ("url", "file"):
        value = data.get(key)
        if isinstance(value, str) and _looks_downloadable(value):
            return value
    return None


def _segment_data(seg: object) -> dict[str, Any]:
    data = getattr(seg, "data", seg)
    return dict(data) if isinstance(data, dict) else {}


async def resolve_image_url(bot: object, seg: object) -> str | None:
    """段里有 URL 就用；否则用 OneBot get_image 动作把 file 换成 URL。

    get_image 在 LLBot 里已实现（返回 data.url），但并非所有协议端都有，
    所以任何异常都吞掉返回 None —— 拿不到图最多漏判一张，绝不影响签到/聊天。
    """
    data = _segment_data(seg)
    url = segment_image_url(data)
    if url is not None:
        return url
    file_name = data.get("file")
    if not isinstance(file_name, str) or not file_name:
        return None
    get_image = getattr(bot, "get_image", None)
    if get_image is None:
        return None
    try:
        info = await get_image(file=file_name)
    except Exception as exc:
        logger.warning(f"get_image 兜底失败: file={file_name}, {exc!r}")
        return None
    candidate = (
        info.get("url") if isinstance(info, dict) else getattr(info, "url", None)
    )
    if isinstance(candidate, str) and _looks_downloadable(candidate):
        return candidate
    return None


def clear_cache() -> None:
    _cache.clear()


async def download_image(
    url: str,
    *,
    max_bytes: int,
    timeout: float,  # noqa: ASYNC109 - 对外签名由计划固定，超时交给 httpx 处理
) -> bytes | None:
    """受限下载；超体积 / 网络错误 / 空响应都返回 None，不抛。"""
    cached = _cache.get(url)
    if cached is not None:
        return cached
    buf = bytearray()
    try:
        async with (
            httpx.AsyncClient(
                timeout=timeout,
                follow_redirects=True,
                transport=_transport,
            ) as client,
            client.stream("GET", url) as resp,
        ):
            resp.raise_for_status()
            declared = resp.headers.get("content-length")
            if declared is not None and int(declared) > max_bytes:
                logger.info(f"图片声明体积超限，跳过: {url}, {declared} > {max_bytes}")
                return None
            async for chunk in resp.aiter_bytes():
                buf.extend(chunk)
                if len(buf) > max_bytes:
                    logger.info(f"图片实际体积超限，中止: {url}, > {max_bytes}")
                    return None
    except Exception as exc:
        logger.warning(f"下载图片失败: {url}, {exc!r}")
        return None
    if not buf:
        return None
    data = bytes(buf)
    if len(_cache) >= _CACHE_MAX:
        _cache.clear()
    _cache[url] = data
    return data
