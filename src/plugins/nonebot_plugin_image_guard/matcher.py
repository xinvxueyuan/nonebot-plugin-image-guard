"""命中判定：最佳帧对过硬门槛 + 帧覆盖率达标。

为什么是「最佳帧对 + 覆盖率」而不是「全部帧都必须像」：
- 动画重新导出后会掉帧/改帧序，逐帧一一对应会漏；
- 但只取「任意一帧像」又太松，所以加覆盖率门槛，防单帧巧合。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from .fingerprint import Fingerprint, FrameSet, compare, relative_gap

_MAX_HAM = 64


@dataclass(frozen=True)
class MatchConfig:
    """一次判定用到的全部阈值。"""

    ham_max: int = 8
    pixel_min: float = 0.90
    aspect_tol: float = 0.08
    size_tol: float = 0.35
    score_min: float = 0.90
    min_frame_coverage: float = 0.5
    weights: Mapping[str, float] = field(
        default_factory=lambda: {
            "hash": 0.45,
            "pixel": 0.35,
            "size": 0.10,
            "aspect": 0.10,
        },
    )


@dataclass(frozen=True)
class MatchResult:
    matched: bool
    score: float
    ham: int
    pixel: float
    coverage: float


def _frame_ok(
    ref: FrameSet,
    other: FrameSet,
    rf: Fingerprint,
    of: Fingerprint,
    cfg: MatchConfig,
) -> tuple[bool, float, int, float]:
    """单帧对是否过硬门槛；返回 (ok, score, ham, pixel)。"""
    sim = compare(
        rf,
        of,
        weights=cfg.weights,
        size_tol=cfg.size_tol,
        aspect_tol=cfg.aspect_tol,
        ref_set=ref,
        other_set=other,
    )
    ok = (
        sim.ham <= cfg.ham_max
        and sim.pixel >= cfg.pixel_min
        and relative_gap(ref.aspect, other.aspect) <= cfg.aspect_tol
        and sim.score >= cfg.score_min
    )
    return ok, sim.score, sim.ham, sim.pixel


def evaluate(ref: FrameSet, other: FrameSet, cfg: MatchConfig) -> MatchResult:
    """完整判定（不短路：覆盖率需要遍历所有来图帧）。"""
    if ref.sha256 == other.sha256:
        return MatchResult(matched=True, score=1.0, ham=0, pixel=1.0, coverage=1.0)
    if ref.flat or other.flat:
        return MatchResult(
            matched=False,
            score=0.0,
            ham=_MAX_HAM,
            pixel=0.0,
            coverage=0.0,
        )
    if not ref.frames or not other.frames:
        return MatchResult(
            matched=False,
            score=0.0,
            ham=_MAX_HAM,
            pixel=0.0,
            coverage=0.0,
        )

    best_score = 0.0
    best_ham = _MAX_HAM
    best_pixel = 0.0
    covered = 0
    for of in other.frames:
        frame_best: tuple[bool, float, int, float] | None = None
        for rf in ref.frames:
            verdict = _frame_ok(ref, other, rf, of, cfg)
            if frame_best is None or verdict[1] > frame_best[1]:
                frame_best = verdict
        assert frame_best is not None
        ok, score, ham, pixel = frame_best
        if ok:
            covered += 1
        if score > best_score or (score == best_score and ham < best_ham):
            best_score, best_ham, best_pixel = score, ham, pixel

    coverage = covered / len(other.frames)
    # 判定只看「有多少来图帧过硬门槛」。best_* 仅用于日志/排序，不参与判定：
    # 每帧的像素门槛已在 _frame_ok 里查过，这里再查一遍会让变异体无法被捕获。
    # covered > 0 是必需的：min_frame_coverage 允许配成 0.0，不能让零命中通过。
    matched = covered > 0 and coverage >= cfg.min_frame_coverage
    return MatchResult(
        matched=matched,
        score=best_score,
        ham=best_ham,
        pixel=best_pixel,
        coverage=coverage,
    )


def match(ref: FrameSet, other: FrameSet, cfg: MatchConfig) -> bool:
    return evaluate(ref, other, cfg).matched


def config_from_plugin() -> MatchConfig:
    from .config import plugin_config

    return MatchConfig(
        ham_max=plugin_config.image_guard_ham_max,
        pixel_min=plugin_config.image_guard_pixel_min,
        aspect_tol=plugin_config.image_guard_aspect_tol,
        size_tol=plugin_config.image_guard_size_tol,
        score_min=plugin_config.image_guard_score_min,
        min_frame_coverage=plugin_config.image_guard_min_frame_coverage,
        weights={
            "hash": plugin_config.image_guard_w_hash,
            "pixel": plugin_config.image_guard_w_pixel,
            "size": plugin_config.image_guard_w_size,
            "aspect": plugin_config.image_guard_w_aspect,
        },
    )
