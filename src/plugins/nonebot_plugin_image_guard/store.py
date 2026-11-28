"""规则与撤回日志的持久化（stdlib sqlite3，无 ORM）。

三张表：
- `guards`：一条规则 = 一个群 + 一个文件级 sha256（精确快路径）+ 尺寸元信息；
- `guard_frames`：规则下抽检帧的 dHash 与 32x32 灰度（模糊匹配用）；
- `recall_log`：每次撤回的流水，供「今日已撤回 N 张」这类统计。

设计要点：
- 每个连接都开 `PRAGMA foreign_keys=ON`（sqlite 默认关，否则级联不生效）。
- `delete_guard` 必须带 group_id：A 群管理员不能删 B 群的规则。
- 连接用完即关：插件是低频写入，没必要维护连接池，也免得跨线程踩 sqlite 限制。
"""

from __future__ import annotations

import logging
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from .fingerprint import Fingerprint, FrameSet

logger = logging.getLogger("nonebot_plugin_image_guard")

_db_path: Path | None = None

_SCHEMA = """
CREATE TABLE IF NOT EXISTS guards (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  group_id    INTEGER NOT NULL,
  sha256      TEXT    NOT NULL,
  width       INTEGER NOT NULL,
  height      INTEGER NOT NULL,
  bytes_len   INTEGER NOT NULL,
  frame_count INTEGER NOT NULL,
  flat        INTEGER NOT NULL,
  note        TEXT    NOT NULL DEFAULT '',
  created_by  INTEGER NOT NULL,
  created_at  REAL    NOT NULL,
  UNIQUE(group_id, sha256)
);
CREATE INDEX IF NOT EXISTS idx_guards_group ON guards(group_id);
CREATE TABLE IF NOT EXISTS guard_frames (
  guard_id  INTEGER NOT NULL,
  idx       INTEGER NOT NULL,
  dhash_hex TEXT    NOT NULL,
  pixels    BLOB    NOT NULL,
  flat      INTEGER NOT NULL,
  PRIMARY KEY (guard_id, idx),
  FOREIGN KEY (guard_id) REFERENCES guards(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS recall_log (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  group_id   INTEGER NOT NULL,
  user_id    INTEGER NOT NULL,
  message_id INTEGER NOT NULL,
  guard_id   INTEGER NOT NULL,
  score      REAL    NOT NULL,
  coverage   REAL    NOT NULL,
  at         REAL    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_recall_group ON recall_log(group_id);
"""


def init(path: Path | str) -> None:
    """指定数据库文件并建表；重复调用无副作用（幂等）。"""
    global _db_path
    _db_path = Path(path)
    _db_path.parent.mkdir(parents=True, exist_ok=True)
    with _conn() as conn:
        conn.executescript(_SCHEMA)
        conn.commit()


@contextmanager
def _conn() -> Iterator[sqlite3.Connection]:
    """打开一个连接；出作用域即关闭，未提交的写会自动回滚。"""
    if _db_path is None:
        raise RuntimeError("store.init() 还没调用")
    conn = sqlite3.connect(_db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
    finally:
        conn.close()


def add_guard(
    *,
    group_id: int,
    fs: FrameSet,
    note: str,
    created_by: int,
    now: float | None = None,
) -> int | None:
    """登记一条规则（含全部抽检帧）；同群已有相同 sha256 时返回 None。"""
    stamp = time.time() if now is None else now
    try:
        with _conn() as conn:
            cur = conn.execute(
                "INSERT INTO guards (group_id, sha256, width, height, bytes_len,"
                " frame_count, flat, note, created_by, created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    group_id,
                    fs.sha256,
                    fs.width,
                    fs.height,
                    fs.bytes_len,
                    len(fs.frames),
                    int(fs.flat),
                    note,
                    created_by,
                    stamp,
                ),
            )
            guard_id = int(cur.lastrowid or 0)
            conn.executemany(
                "INSERT INTO guard_frames (guard_id, idx, dhash_hex, pixels, flat)"
                " VALUES (?,?,?,?,?)",
                [
                    (guard_id, idx, f.dhash_hex, f.pixels, int(f.flat))
                    for idx, f in enumerate(fs.frames)
                ],
            )
            conn.commit()
    except sqlite3.IntegrityError:
        # UNIQUE(group_id, sha256)：重复登记，交给调用方提示「已经在了」
        return None
    return guard_id


def list_guards(group_id: int) -> list[sqlite3.Row]:
    """按登记顺序返回某群的全部规则（sqlite3.Row，可直接按列名取值）。"""
    with _conn() as conn:
        rows = conn.execute(
            "SELECT * FROM guards WHERE group_id=? ORDER BY id",
            (group_id,),
        ).fetchall()
    return list(rows)


def has_guards(group_id: int) -> bool:
    with _conn() as conn:
        row = conn.execute(
            "SELECT 1 FROM guards WHERE group_id=? LIMIT 1",
            (group_id,),
        ).fetchone()
    return row is not None


def delete_guard(guard_id: int, *, group_id: int) -> bool:
    """按 id + 群删除；群不匹配返回 False 且不动任何行。

    先查归属再动手：如果先删帧再校验群，跨群调用会把别人的帧删掉而留下空壳规则。
    """
    with _conn() as conn:
        owned = conn.execute(
            "SELECT 1 FROM guards WHERE id=? AND group_id=?",
            (guard_id, group_id),
        ).fetchone()
        if owned is None:
            return False
        conn.execute("DELETE FROM guard_frames WHERE guard_id=?", (guard_id,))
        conn.execute(
            "DELETE FROM guards WHERE id=? AND group_id=?",
            (guard_id, group_id),
        )
        conn.commit()
    return True


def frames_of(guard_id: int) -> list[sqlite3.Row]:
    with _conn() as conn:
        rows = conn.execute(
            "SELECT * FROM guard_frames WHERE guard_id=? ORDER BY idx",
            (guard_id,),
        ).fetchall()
    return list(rows)


def _frame_of(row: sqlite3.Row) -> Fingerprint:
    return Fingerprint(
        dhash=int(row["dhash_hex"], 16),
        pixels=bytes(row["pixels"]),
        flat=bool(row["flat"]),
    )


def frame_set_of(row: sqlite3.Row) -> FrameSet:
    """把 guards 行还原成 FrameSet（帧从 guard_frames 读）。"""
    frames = tuple(_frame_of(frame_row) for frame_row in frames_of(int(row["id"])))
    return FrameSet(
        sha256=str(row["sha256"]),
        width=int(row["width"]),
        height=int(row["height"]),
        bytes_len=int(row["bytes_len"]),
        frames=frames,
        flat=bool(row["flat"]),
    )


def log_recall(
    *,
    group_id: int,
    user_id: int,
    message_id: int,
    guard_id: int,
    score: float,
    coverage: float,
    now: float | None = None,
) -> None:
    stamp = time.time() if now is None else now
    with _conn() as conn:
        conn.execute(
            "INSERT INTO recall_log"
            " (group_id, user_id, message_id, guard_id, score, coverage, at)"
            " VALUES (?,?,?,?,?,?,?)",
            (group_id, user_id, message_id, guard_id, score, coverage, stamp),
        )
        conn.commit()


def recall_count(group_id: int) -> int:
    with _conn() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM recall_log WHERE group_id=?",
            (group_id,),
        ).fetchone()
    return int(row["n"]) if row is not None else 0
