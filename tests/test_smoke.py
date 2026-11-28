def test_plugin_imports() -> None:
    import nonebot_plugin_image_guard as pkg

    assert pkg.__plugin_meta__.name == "图片守卫"
