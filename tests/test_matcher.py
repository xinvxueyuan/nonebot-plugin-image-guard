from __future__ import annotations

from nonebot_plugin_image_guard.fingerprint import Fingerprint, FrameSet
from nonebot_plugin_image_guard.matcher import MatchConfig, evaluate, match


def frame(*, dhash=0, gray=0, flat=False) -> Fingerprint:
    return Fingerprint(dhash=dhash, pixels=bytes([gray]) * (32 * 32), flat=flat)


def fs(
    *,
    sha="a" * 64,
    frames=None,
    size=(100, 100),
    nbytes=1000,
    flat=False,
) -> FrameSet:
    picked = frames if frames is not None else [frame()]
    return FrameSet(
        sha256=sha,
        width=size[0],
        height=size[1],
        bytes_len=nbytes,
        frames=tuple(picked),
        flat=flat,
    )


CFG = MatchConfig(
    ham_max=8,
    pixel_min=0.90,
    aspect_tol=0.08,
    size_tol=0.35,
    score_min=0.90,
    min_frame_coverage=0.5,
    weights={"hash": 0.45, "pixel": 0.35, "size": 0.10, "aspect": 0.10},
)


def test_exact_sha256_hits_even_if_flat() -> None:
    a = fs(sha="deadbeef" * 8, flat=True)
    b = fs(sha="deadbeef" * 8, frames=[frame(gray=200)], flat=True)
    assert match(a, b, CFG) is True


def test_flat_never_fuzzy_matches() -> None:
    a = fs(sha="01" * 32, frames=[frame(gray=255)], flat=True)
    b = fs(sha="02" * 32, frames=[frame(gray=254)], flat=True)
    assert match(a, b, CFG) is False


def test_single_frame_identical_hits() -> None:
    a = fs(sha="03" * 32, frames=[frame(dhash=0b1010)])
    b = fs(sha="04" * 32, frames=[frame(dhash=0b1010)])
    assert match(a, b, CFG) is True


def test_far_hash_misses() -> None:
    a = fs(sha="05" * 32, frames=[frame(dhash=0)])
    b = fs(sha="06" * 32, frames=[frame(dhash=0xFFFFFFFFFFFFFFFF)])
    assert match(a, b, CFG) is False


def test_aspect_out_of_tolerance_misses() -> None:
    a = fs(sha="07" * 32, frames=[frame()], size=(100, 100))
    b = fs(sha="08" * 32, frames=[frame()], size=(100, 200))
    assert match(a, b, CFG) is False


def test_animated_reordered_frames_still_hit() -> None:
    """同一组帧换顺序（或只抽到不同子集）仍应命中：比的是帧集合，不是帧序号。"""
    frames_ref = [frame(dhash=0b0001), frame(dhash=0b0110), frame(dhash=0b1000)]
    frames_in = [frame(dhash=0b1000), frame(dhash=0b0001)]
    a = fs(sha="09" * 32, frames=frames_ref)
    b = fs(sha="0a" * 32, frames=frames_in)
    assert match(a, b, CFG) is True


def test_zero_coverage_fails() -> None:
    """来图所有帧都跟参考帧不匹配 -> 覆盖率 0 -> 不命中。"""
    a = fs(sha="0b" * 32, frames=[frame(dhash=0), frame(dhash=0)])
    b = fs(sha="0c" * 32, frames=[frame(dhash=0xFFFFFFFFFFFFFFFF)] * 2)
    assert match(a, b, CFG) is False


def test_coverage_gate_blocks_single_frame_luck() -> None:
    """4 帧里只有 1 帧像（覆盖率 0.25 < 0.5）-> 不命中。"""
    ref = fs(sha="0d" * 32, frames=[frame(dhash=0b1010)])
    in_frames = [
        frame(dhash=0b1010),
        frame(dhash=0xFFFF0000),
        frame(dhash=0x0000FFFF),
        frame(dhash=0xFFFF00FF),
    ]
    other = fs(sha="0e" * 32, frames=in_frames)
    assert match(ref, other, CFG) is False


def test_coverage_threshold_is_configurable() -> None:
    ref = fs(sha="0f" * 32, frames=[frame(dhash=0b1010)])
    in_frames = [frame(dhash=0b1010), frame(dhash=0xFFFF0000)]
    other = fs(sha="10" * 32, frames=in_frames)
    loose = MatchConfig(**{**CFG.__dict__, "min_frame_coverage": 0.4})
    strict = MatchConfig(**{**CFG.__dict__, "min_frame_coverage": 0.6})
    assert match(ref, other, loose) is True
    assert match(ref, other, strict) is False


def test_pixel_gate_blocks_close_hash_with_different_pixels() -> None:
    """dHash 很接近但像素差得多：必须被 pixel_min 硬门槛挡住。"""
    ref = fs(sha="11" * 32, frames=[frame(dhash=0b1010, gray=0)])
    other = fs(sha="12" * 32, frames=[frame(dhash=0b1010, gray=31)])
    assert match(ref, other, CFG) is False


def test_pixel_gate_zero_similarity_single_frame_fails() -> None:
    """单帧、汉明 0，但像素完全不同：覆盖率必须是 0，判定不命中。"""
    ref = fs(sha="13" * 32, frames=[frame(dhash=0, gray=0)])
    other = fs(sha="14" * 32, frames=[frame(dhash=0, gray=255)])
    assert match(ref, other, CFG) is False
    assert evaluate(ref, other, CFG).coverage == 0.0


def test_pixel_gate_near_identical_single_frame_hits() -> None:
    """对照组：同样单帧汉明 0，像素几乎一样时必须命中（证明上条不是恒不命中）。"""
    ref = fs(sha="15" * 32, frames=[frame(dhash=0, gray=0)])
    other = fs(sha="16" * 32, frames=[frame(dhash=0, gray=3)])
    assert match(ref, other, CFG) is True
