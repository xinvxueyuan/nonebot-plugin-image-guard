from __future__ import annotations

import io

import pytest
from PIL import Image


def make_png(color=(200, 30, 30), size=(120, 90)) -> bytes:
    im = Image.new("RGB", size, color)
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def make_noisy_png(seed: int, size=(120, 90)) -> bytes:
    """有纹理的图：纯色图 dHash 恒为 0，不能用来测相似度。"""
    import random

    rnd = random.Random(seed)
    im = Image.new("RGB", size)
    px = im.load()
    assert px is not None
    for y in range(size[1]):
        for x in range(size[0]):
            px[x, y] = (rnd.randrange(256), rnd.randrange(256), rnd.randrange(256))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def make_gif(frames: int, size=(120, 90)) -> bytes:
    """造一段真动图：每帧颜色不同。"""
    imgs = []
    for i in range(frames):
        im = Image.new("RGB", size, ((i * 30) % 256, (i * 60) % 256, (i * 90) % 256))
        imgs.append(im)
    buf = io.BytesIO()
    imgs[0].save(
        buf,
        "GIF",
        save_all=True,
        append_images=imgs[1:],
        duration=80,
        loop=0,
    )
    return buf.getvalue()


def test_static_image_has_single_frame() -> None:
    from nonebot_plugin_image_guard.fingerprint import frames_from_bytes

    result = frames_from_bytes(make_noisy_png(1))
    assert result is not None
    assert len(result.frames) == 1
    assert result.width == 120 and result.height == 90
    assert len(result.sha256) == 64
    assert len(result.frames[0].pixels) == 32 * 32


def test_animated_gif_is_sampled_to_max_frames() -> None:
    from nonebot_plugin_image_guard.fingerprint import frames_from_bytes

    result = frames_from_bytes(make_gif(12), max_frames=6)
    assert result is not None
    assert len(result.frames) == 6, f"应抽 6 帧，实际 {len(result.frames)}"


def test_sampling_keeps_first_frame_and_is_evenly_spaced() -> None:
    from nonebot_plugin_image_guard.fingerprint import frames_from_bytes

    # 逐帧纯色递增，帧 0 = (0,0,0)，帧 11 = (330%256, 660%256, 990%256)
    result = frames_from_bytes(make_gif(12), max_frames=6)
    assert result is not None
    # 首帧必须是第 0 帧（纯黑 → 灰度均值 0）
    assert sum(result.frames[0].pixels) / len(result.frames[0].pixels) == pytest.approx(
        0,
        abs=1,
    )
    # 相邻抽样帧之间应当有可见差异（等距抽样而非同一帧重复）
    first = result.frames[0].pixels
    last = result.frames[-1].pixels
    assert sum(abs(a - b) for a, b in zip(first, last, strict=False)) > 1000


def test_gif_with_fewer_frames_than_max_keeps_all() -> None:
    from nonebot_plugin_image_guard.fingerprint import frames_from_bytes

    result = frames_from_bytes(make_gif(3), max_frames=6)
    assert result is not None and len(result.frames) == 3


def test_fingerprint_rejects_non_image() -> None:
    from nonebot_plugin_image_guard.fingerprint import frames_from_bytes

    assert frames_from_bytes(b"not an image at all") is None


def test_fingerprint_rejects_pixel_bomb() -> None:
    from nonebot_plugin_image_guard.fingerprint import frames_from_bytes

    big = make_png(size=(8000, 8000))
    assert frames_from_bytes(big, max_pixels=1_000_000) is None


def test_same_image_reencoded_is_highly_similar() -> None:
    from nonebot_plugin_image_guard.fingerprint import compare, frames_from_bytes

    src = make_noisy_png(7)
    im = Image.open(io.BytesIO(src))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=95)

    a = frames_from_bytes(src)
    b = frames_from_bytes(buf.getvalue())
    assert a is not None and b is not None
    sim = compare(
        a.frames[0],
        b.frames[0],
        weights={"hash": 0.45, "pixel": 0.35, "size": 0.10, "aspect": 0.10},
        size_tol=0.35,
        aspect_tol=0.08,
    )
    assert sim.ham <= 8
    assert sim.pixel >= 0.90


def test_different_images_are_far() -> None:
    from nonebot_plugin_image_guard.fingerprint import compare, frames_from_bytes

    a = frames_from_bytes(make_noisy_png(1))
    b = frames_from_bytes(make_noisy_png(2))
    assert a is not None and b is not None
    sim = compare(
        a.frames[0],
        b.frames[0],
        weights={"hash": 0.45, "pixel": 0.35, "size": 0.10, "aspect": 0.10},
        size_tol=0.35,
        aspect_tol=0.08,
    )
    assert sim.ham > 8 or sim.pixel < 0.90


def test_flat_flags_are_per_file() -> None:
    from nonebot_plugin_image_guard.fingerprint import frames_from_bytes

    flat = frames_from_bytes(make_png((255, 255, 255)))
    assert flat is not None and flat.flat is True

    noisy = frames_from_bytes(make_noisy_png(3))
    assert noisy is not None and noisy.flat is False
