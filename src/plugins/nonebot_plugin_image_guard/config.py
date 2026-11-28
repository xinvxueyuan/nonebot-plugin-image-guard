"""插件配置（env 键 = 字段名大写，NoneBot 约定，大小写不敏感）。"""

from __future__ import annotations

from nonebot import get_plugin_config
from nonebot.config import BaseSettings
from pydantic import Field


class Config(BaseSettings):
    """图片守卫配置。

    生效范围必须显式配置：`IMAGE_GUARD_GROUPS=[1094538078]`。
    留空 = 插件完全不工作（宁可不动，也不要误伤全群）。
    """

    image_guard_groups: set[int] = Field(default_factory=set)
    image_guard_cmd: str = "守卫"

    # ── 匹配阈值 ──
    # dHash 汉明距离上限（64 bit）；重编码同一张图通常 0~4，不同图通常 20+
    image_guard_ham_max: int = Field(default=8, ge=0, le=64)
    # 32x32 灰度的 L1 相似度下限
    image_guard_pixel_min: float = Field(default=0.90, ge=0.0, le=1.0)
    # 宽高比相对偏差上限（硬门槛）
    image_guard_aspect_tol: float = Field(default=0.08, gt=0.0, le=1.0)
    # 字节数相对偏差上限（只影响加权分，不做硬门槛）
    image_guard_size_tol: float = Field(default=0.35, gt=0.0, le=1.0)
    # 加权总分下限
    image_guard_score_min: float = Field(default=0.90, ge=0.0, le=1.0)
    # 动图最多抽检多少帧（含首帧）
    image_guard_max_frames: int = Field(default=6, ge=1, le=30)
    # 命中帧占来图帧数的比例下限（防「只有一帧碰巧像」）
    image_guard_min_frame_coverage: float = Field(default=0.5, ge=0.0, le=1.0)

    # ── 权重（代码里按总和归一，不要求手动凑 1.0）──
    image_guard_w_hash: float = Field(default=0.45, ge=0.0)
    image_guard_w_pixel: float = Field(default=0.35, ge=0.0)
    image_guard_w_size: float = Field(default=0.10, ge=0.0)
    image_guard_w_aspect: float = Field(default=0.10, ge=0.0)

    # ── 资源限制 ──
    image_guard_max_bytes: int = Field(default=20 * 1024 * 1024, ge=1024)
    image_guard_timeout_seconds: float = Field(default=8.0, gt=0.0, le=60.0)
    # 解码前的像素预算（挡住「小文件大像素」的压缩炸弹）
    image_guard_max_pixels: int = Field(default=40_000_000, ge=10_000)


plugin_config = get_plugin_config(Config)
