"""变异门禁：把每条判据故意改坏，确认测试真的变红。

判据（两条都要满足才算捕获）：
1. 该变异体的测试子集退出码非零；
2. 输出里出现 `FAILED ...::test_x` 这样的真实断言失败行。

只有收集错误 / 语法错（没有 FAILED 行）算「假捕获」，一律按漏网处理。
锚点必须唯一命中：命中次数 != 1 说明代码改了而脚本没跟上，计入分母按漏网算。

用法：uv run python scripts/mutation_check.py
"""

from __future__ import annotations

import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
PKG = ROOT / "src/plugins/nonebot_plugin_image_guard"
FINGERPRINT = PKG / "fingerprint.py"
MATCHER = PKG / "matcher.py"
STORE = PKG / "store.py"
HANDLE = PKG / "handle.py"
COMMANDS = PKG / "commands.py"

# 本仓没有 pytest-cov，绝不能加 --no-cov（pytest 会报 unrecognized arguments）
_COMMON = ["-q", "-p", "no:cacheprovider", "-x"]
_TIMEOUT = 900

SUBSETS: dict[str, list[str]] = {
    "M1": ["tests/test_matcher.py", *_COMMON],
    "M2": ["tests/test_matcher.py", *_COMMON],
    "M3": ["tests/test_matcher.py", *_COMMON],
    "M4": ["tests/test_matcher.py", *_COMMON],
    "M5": ["tests/test_store.py", *_COMMON],
    "M6": ["tests/test_fingerprint.py", *_COMMON],
    "M7": ["tests/test_commands.py", *_COMMON],
    "M8": ["tests/test_handle.py", *_COMMON],
    "M9": ["tests/test_fingerprint.py", *_COMMON],
    "M10": ["tests/test_matcher.py", *_COMMON],
}

MUTATIONS: list[tuple[str, pathlib.Path, str, str]] = [
    (
        "M1 像素相似度门槛失效（长得多不像都放行）",
        MATCHER,
        "and sim.pixel >= cfg.pixel_min",
        "and sim.pixel >= 0.0",
    ),
    (
        "M2 纯色图也做模糊匹配（白底图互相撤回）",
        MATCHER,
        "if ref.flat or other.flat:",
        "if False:",
    ),
    (
        "M3 忽略宽高比（裁切后仍判命中）",
        MATCHER,
        "and relative_gap(ref.aspect, other.aspect) <= cfg.aspect_tol",
        "and True",
    ),
    (
        "M4 精确 sha256 快路径失效",
        MATCHER,
        "if ref.sha256 == other.sha256:",
        "if False:",
    ),
    (
        "M5 删除不校验群归属（跨群误删）",
        STORE,
        "        if owned is None:\n            return False\n",
        "        if False:\n            return False\n",
    ),
    (
        "M6 不拦像素炸弹",
        FINGERPRINT,
        "if width * height > max_pixels:",
        "if False:",
    ),
    (
        "M7 普通群员可随意增删规则",
        COMMANDS,
        "return str(event.user_id) in superusers",
        "return True",
    ),
    (
        "M8 无规则也走匹配流程（空规则群也下载图片）",
        HANDLE,
        "if not store.has_guards(event.group_id):",
        "if False:",
    ),
    (
        "M9 动图只取首帧（抽帧退化）",
        FINGERPRINT,
        "for idx in sample_indices(total, max_frames):",
        "for idx in sample_indices(1, max_frames):",
    ),
    (
        "M10 覆盖率门槛失效（单帧巧合即撤回）",
        MATCHER,
        "and coverage >= cfg.min_frame_coverage",
        "and coverage >= 0.0",
    ),
]


def run(subset: list[str]) -> tuple[bool, str]:
    """跑一个测试子集；返回 (是否全绿, 第一条 FAILED 行)。"""
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", *subset],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=_TIMEOUT,
    )
    out = (proc.stdout or "") + (proc.stderr or "")
    failed = next(
        (line.strip() for line in out.splitlines() if line.startswith("FAILED")),
        "",
    )
    return proc.returncode == 0, failed


def main() -> int:
    print("=== 基线 ===")
    green, detail = run(["tests/", *_COMMON])
    if not green:
        print(f"  ✗ 基线已红 —— 先修好再来：{detail or '见 pytest 输出'}")
        return 1
    print("  ✓ 全绿")

    print("=== 变异 ===")
    caught = 0
    for label, path, old, new in MUTATIONS:
        key = label.split(" ", 1)[0]
        orig_bytes = path.read_bytes()
        # 统一按 LF 计数/替换：有的文件是 CRLF 检出，不能被换行符干扰
        orig = orig_bytes.decode("utf-8").replace("\r\n", "\n")
        hits = orig.count(old)
        if hits != 1:
            print(f"  [锚点失效] {label}：原文命中 {hits} 次 —— 跳过")
            continue
        path.write_text(orig.replace(old, new, 1), encoding="utf-8", newline="\n")
        try:
            green, detail = run(SUBSETS[key])
        finally:
            # 原样还原（用原始字节写回，连换行符都不动）
            path.write_bytes(orig_bytes)
        if green:
            print(f"  [漏网] {label}：测试仍全绿")
        elif detail:
            caught += 1
            print(f"  [捕获] {label} -> {detail}")
        else:
            print(f"  [假捕获] {label}：红了但没有 FAILED 行（收集错误不算捕获）")

    total = len(MUTATIONS)
    print(f"=== 捕获 {caught}/{total} ===")
    return 0 if caught == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
