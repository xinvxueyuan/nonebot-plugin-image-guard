"""图片指纹与相似度：文件级 sha256 + 逐帧 dHash / 32x32 灰度。

为什么逐帧：LLBot 把表情包给成 `raw300.gif`（动图）。只比首帧会让「同一系列
表情的不同帧」或「同图重新导出后首帧变了」判错；等距抽检多帧既省内存又能覆盖
一整段动画。

设计要点：
- 不保留原图。像素比对存 32x32 灰度（1024 字节/帧）。
- `FrameSet.sha256` 是**整个文件**的哈希（精确快路径）；逐帧只比 dHash/像素。
- 纯色/近纯色图（flat）两两天生相似，matcher 会禁止对它们做模糊匹配。
"""

from __future__ import annotations

import hashlib
import io
from collections.abc import Mapping
from dataclasses import dataclass

from PIL import Image, ImageStat, UnidentifiedImageError

#: 像素比对用的统一网格
PIXEL_SIDE = 32
#: dHash 采样网格：9 列 × 8 行
_HASH_SIZE = (9, 8)
#: 灰度标准差低于此值视为纯色/近纯色
_FLAT_STDDEV = 2.0
#: 动图默认最多抽多少帧（含首帧）
DEFAULT_MAX_FRAMES = 6


@dataclass(frozen=True)
class Fingerprint:
    """**单帧**指纹。"""

    dhash: int
    pixels: bytes
    flat: bool

    @property
    def dhash_hex(self) -> str:
        return f"{self.dhash:016x}"


@dataclass(frozen=True)
class FrameSet:
    """**一张图（可能是动图）**的指纹集合。"""

    sha256: str
    width: int
    height: int
    bytes_len: int
    frames: tuple[Fingerprint, ...]
    flat: bool

    @property
    def aspect(self) -> float:
        return self.width / self.height if self.height else 1.0


@dataclass(frozen=True)
class Similarity:
    """单帧对比的中间量。"""

    score: float
    ham: int
    pixel: float
    size_sim: float
    aspect_sim: float


def _dhash(gray: Image.Image) -> int:
    small = gray.resize(_HASH_SIZE, Image.Resampling.LANCZOS)
    data = small.tobytes()  # "L"：9*8 = 72 字节
    bits = 0
    for row in range(8):
        base = row * 9
        for col in range(8):
            bits = (bits << 1) | int(data[base + col] > data[base + col + 1])
    return bits


def _pixels(gray: Image.Image) -> bytes:
    return gray.resize((PIXEL_SIDE, PIXEL_SIDE), Image.Resampling.LANCZOS).tobytes()


def _frame_fingerprint(rgb: Image.Image) -> Fingerprint:
    gray = rgb.convert("L")
    return Fingerprint(
        dhash=_dhash(gray),
        pixels=_pixels(gray),
        flat=ImageStat.Stat(gray).stddev[0] < _FLAT_STDDEV,
    )


def sample_indices(total: int, max_frames: int) -> list[int]:
    """等距抽样：首帧必含，末帧在 n>max 时也含。

    例：total=12, max=6 -> [0, 2, 4, 7, 9, 11]（末帧取 n-1 保证覆盖到结尾）。
    """
    if total <= 1:
        return [0]
    if total <= max_frames:
        return list(range(total))
    if max_frames <= 1:
        return [0]
    step = (total - 1) / (max_frames - 1)
    idx = sorted({round(i * step) for i in range(max_frames)})
    return idx


def frames_from_bytes(
    data: bytes,
    *,
    max_pixels: int = 40_000_000,
    max_frames: int = DEFAULT_MAX_FRAMES,
) -> FrameSet | None:
    """把图片字节算成帧指纹集合；不是图片 / 超像素预算返回 None。"""
    try:
        im = Image.open(io.BytesIO(data))
        width, height = im.size
        if width <= 0 or height <= 0:
            return None
        if width * height > max_pixels:
            return None
        total = getattr(im, "n_frames", 1) or 1
        picked: list[Fingerprint] = []
        for idx in sample_indices(total, max_frames):
            im.seek(idx)
            im.load()
            picked.append(_frame_fingerprint(im.convert("RGB")))
    except (UnidentifiedImageError, OSError, ValueError, EOFError):
        return None
    if not picked:
        return None
    return FrameSet(
        sha256=hashlib.sha256(data).hexdigest(),
        width=width,
        height=height,
        bytes_len=len(data),
        frames=tuple(picked),
        flat=all(f.flat for f in picked),
    )


def _l1_similarity(a: bytes, b: bytes) -> float:
    if len(a) != len(b) or not a:
        return 0.0
    diff = sum(abs(x - y) for x, y in zip(a, b, strict=False))
    return 1.0 - diff / (len(a) * 255)


def relative_gap(a: float, b: float) -> float:
    hi = max(a, b)
    if hi <= 0:
        return 0.0
    return abs(a - b) / hi


def _clamped_similarity(gap: float, tol: float) -> float:
    if tol <= 0:
        return 0.0
    return max(0.0, 1.0 - gap / tol)


def compare(
    ref: Fingerprint,
    other: Fingerprint,
    *,
    weights: Mapping[str, float],
    size_tol: float,
    aspect_tol: float,
    ref_set: FrameSet | None = None,
    other_set: FrameSet | None = None,
) -> Similarity:
    """**单帧对**加权分。

    体积/比例是文件级属性：传了 `ref_set`/`other_set` 就用它们算，
    否则退化为 1.0（只比帧特征）。
    """
    ham = (ref.dhash ^ other.dhash).bit_count()
    pixel = _l1_similarity(ref.pixels, other.pixels)
    if ref_set is not None and other_set is not None:
        aspect_sim = _clamped_similarity(
            relative_gap(ref_set.aspect, other_set.aspect),
            aspect_tol,
        )
        size_sim = _clamped_similarity(
            relative_gap(float(ref_set.bytes_len), float(other_set.bytes_len)),
            size_tol,
        )
    else:
        aspect_sim = size_sim = 1.0
    hash_sim = 1.0 - ham / 64.0
    total = (
        weights.get("hash", 0.0) * hash_sim
        + weights.get("pixel", 0.0) * pixel
        + weights.get("size", 0.0) * size_sim
        + weights.get("aspect", 0.0) * aspect_sim
    )
    return Similarity(
        score=total / (sum(weights.values()) or 1.0),
        ham=ham,
        pixel=pixel,
        size_sim=size_sim,
        aspect_sim=aspect_sim,
    )
