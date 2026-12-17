from tracker.config import load_config


def test_repo_config_covers_four_cities():
    cfg = load_config()
    assert {r.city for r in cfg.routes} == {"tokyo", "osaka", "fukuoka", "sapporo"}
    assert cfg.settings["sources"][0] == "travelpayouts"
