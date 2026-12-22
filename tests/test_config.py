from basis import config


def test_paths_point_at_the_repo():
    assert (config.PROJECT_ROOT / "pyproject.toml").is_file()
    assert config.DATA_DIR == config.PROJECT_ROOT / "data"
