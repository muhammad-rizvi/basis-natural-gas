from basis import config


def test_paths_point_at_the_repo():
    assert (config.PROJECT_ROOT / "pyproject.toml").is_file()
    assert config.DATA_DIR == config.PROJECT_ROOT / "data"


def test_every_series_has_a_complete_data_dictionary_entry():
    series = [*config.STORAGE_SERIES, config.HENRY_HUB_SERIES]
    assert len({s.series_id for s in series}) == 7
    for s in series:
        assert all([s.name, s.unit, s.frequency, s.source_route, s.description])


def test_city_weights_add_up_to_one():
    assert abs(sum(config.city_weights().values()) - 1) < 1e-9
