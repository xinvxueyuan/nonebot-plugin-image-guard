"""store.py 的行为测试：规则、逐帧指纹、撤回日志。"""

from __future__ import annotations

from nonebot_plugin_image_guard import store
from nonebot_plugin_image_guard.fingerprint import Fingerprint, FrameSet

SHA_A = "a" * 64
SHA_B = "b" * 64


def _frame(seed: int) -> Fingerprint:
    return Fingerprint(
        dhash=0x0123456789ABCDEF ^ seed,
        pixels=bytes([seed]) * 1024,
        flat=False,
    )


def _frameset(count: int = 3, *, sha: str = SHA_A, flat: bool = False) -> FrameSet:
    return FrameSet(
        sha256=sha,
        width=300,
        height=200,
        bytes_len=12_345,
        frames=tuple(_frame(i) for i in range(count)),
        flat=flat,
    )


def test_init_is_idempotent(tmp_path) -> None:
    path = tmp_path / "nested" / "guard.sqlite3"
    store.init(path)
    store.init(path)
    assert path.exists()
    assert store.has_guards(1) is False


def test_add_guard_then_list_guards() -> None:
    guard_id = store.add_guard(
        group_id=100,
        fs=_frameset(4),
        note="群规",
        created_by=42,
        now=1000.0,
    )
    assert guard_id is not None
    assert guard_id > 0

    rows = store.list_guards(100)
    assert len(rows) == 1
    row = rows[0]
    assert row["id"] == guard_id
    assert row["group_id"] == 100
    assert row["sha256"] == SHA_A
    assert row["frame_count"] == 4
    assert row["note"] == "群规"
    assert row["created_by"] == 42
    assert row["created_at"] == 1000.0
    assert store.list_guards(999) == []


def test_frames_of_returns_ordered_frames() -> None:
    fs = _frameset(3)
    guard_id = store.add_guard(group_id=100, fs=fs, note="", created_by=1, now=1.0)
    assert guard_id is not None

    rows = store.frames_of(guard_id)
    assert [row["idx"] for row in rows] == [0, 1, 2]
    assert [row["dhash_hex"] for row in rows] == [f.dhash_hex for f in fs.frames]
    assert [bytes(row["pixels"]) for row in rows] == [f.pixels for f in fs.frames]
    assert all(len(row["pixels"]) == 1024 for row in rows)
    assert [bool(row["flat"]) for row in rows] == [f.flat for f in fs.frames]
    assert store.frames_of(guard_id + 1000) == []


def test_add_same_sha_in_same_group_returns_none() -> None:
    first = store.add_guard(
        group_id=100,
        fs=_frameset(3),
        note="",
        created_by=1,
        now=1.0,
    )
    assert first is not None
    duplicate = store.add_guard(
        group_id=100,
        fs=_frameset(1, sha=SHA_A),
        note="重复",
        created_by=2,
        now=2.0,
    )
    assert duplicate is None
    assert len(store.list_guards(100)) == 1
    assert len(store.frames_of(first)) == 3

    other_group = store.add_guard(
        group_id=200,
        fs=_frameset(3),
        note="",
        created_by=1,
        now=3.0,
    )
    assert other_group is not None
    assert other_group != first


def test_delete_guard_refuses_other_group() -> None:
    guard_id = store.add_guard(
        group_id=100,
        fs=_frameset(3),
        note="",
        created_by=1,
        now=1.0,
    )
    assert guard_id is not None

    assert store.delete_guard(guard_id, group_id=200) is False
    assert len(store.list_guards(100)) == 1
    assert len(store.frames_of(guard_id)) == 3


def test_delete_guard_removes_frames() -> None:
    guard_id = store.add_guard(
        group_id=100,
        fs=_frameset(3),
        note="",
        created_by=1,
        now=1.0,
    )
    assert guard_id is not None

    assert store.delete_guard(guard_id, group_id=100) is True
    assert store.list_guards(100) == []
    assert store.frames_of(guard_id) == []
    assert store.has_guards(100) is False
    assert store.delete_guard(guard_id, group_id=100) is False


def test_has_guards_empty_group_is_false() -> None:
    assert store.has_guards(555) is False
    store.add_guard(group_id=555, fs=_frameset(2, sha=SHA_B), note="", created_by=1)
    assert store.has_guards(555) is True
    assert store.has_guards(556) is False


def test_frame_set_of_round_trips() -> None:
    fs = _frameset(5, flat=True)
    guard_id = store.add_guard(group_id=100, fs=fs, note="", created_by=1, now=1.0)
    assert guard_id is not None

    row = store.list_guards(100)[0]
    restored = store.frame_set_of(row)
    assert isinstance(restored, FrameSet)
    assert restored.sha256 == fs.sha256
    assert (restored.width, restored.height, restored.bytes_len) == (300, 200, 12_345)
    assert len(restored.frames) == 5
    assert restored.flat is True
    assert restored.aspect == 1.5
    assert restored.frames[2] == fs.frames[2]


def test_log_recall_and_recall_count() -> None:
    store.log_recall(
        group_id=100,
        user_id=7,
        message_id=7001,
        guard_id=3,
        score=0.91,
        coverage=0.8,
        now=123.0,
    )
    store.log_recall(
        group_id=100,
        user_id=8,
        message_id=7002,
        guard_id=3,
        score=0.5,
        coverage=0.25,
        now=124.0,
    )
    store.log_recall(
        group_id=200,
        user_id=9,
        message_id=7003,
        guard_id=4,
        score=0.7,
        coverage=0.6,
        now=125.0,
    )
    assert store.recall_count(100) == 2
    assert store.recall_count(200) == 1
    assert store.recall_count(300) == 0

    with store._conn() as conn:
        row = conn.execute("SELECT * FROM recall_log WHERE message_id=7001").fetchone()
    assert row is not None
    assert row["user_id"] == 7
    assert row["guard_id"] == 3
    assert row["score"] == 0.91
    assert row["coverage"] == 0.8
    assert row["at"] == 123.0


def test_foreign_keys_pragma_is_on_for_every_connection() -> None:
    guard_id = store.add_guard(
        group_id=100,
        fs=_frameset(2),
        note="",
        created_by=1,
        now=1.0,
    )
    assert guard_id is not None

    with store._conn() as conn:
        enabled = conn.execute("PRAGMA foreign_keys").fetchone()[0]
        assert enabled == 1
        conn.execute("DELETE FROM guards WHERE id=?", (guard_id,))
        conn.commit()

    assert store.frames_of(guard_id) == []


def test_schema_has_expected_tables() -> None:
    with store._conn() as conn:
        names = {
            row["name"]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
    assert {"guards", "guard_frames", "recall_log"} <= names
