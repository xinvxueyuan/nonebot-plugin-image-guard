def test_defaults_are_sane() -> None:
    from nonebot_plugin_image_guard.config import Config

    c = Config()
    assert c.image_guard_groups == set()
    assert c.image_guard_cmd == "守卫"
    assert 0.0 < c.image_guard_score_min <= 1.0
    assert c.image_guard_ham_max == 8


def test_frame_defaults() -> None:
    from nonebot_plugin_image_guard.config import Config

    c = Config()
    assert c.image_guard_max_frames == 6
    assert c.image_guard_min_frame_coverage == 0.5


def test_env_parsing(monkeypatch) -> None:
    from nonebot_plugin_image_guard.config import Config

    monkeypatch.setenv("IMAGE_GUARD_GROUPS", "[1094538078, 868258211]")
    c = Config()
    assert c.image_guard_groups == {1094538078, 868258211}
