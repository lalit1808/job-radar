import settings


def test_config_loads():
    assert settings.get("scoring.daily_cap") > 0
    assert settings.cv_codes()


def test_country_priority_by_keyword():
    top = settings.top_country()
    assert settings.country_priority("arbeitnow", f"Somewhere, {top['name']}") == top["priority"]
    assert settings.country_priority("arbeitnow", "Lisbon, Portugal") == settings.get("locations.default_priority")


def test_local_source_gets_top_priority():
    for src in settings.local_sources():
        assert settings.country_priority(src, "") == settings.top_country()["priority"]


def test_constraints_mention_wanted_and_cvs():
    text = settings.constraints_text()
    assert "WANTS" in text and "does NOT want" in text
    for code in settings.cv_codes():
        assert code in settings.cv_options_text()


def test_cron_schedule():
    hh, mm = settings.get("schedule.run_time").split(":")
    assert settings.cron_schedule() == f"{int(mm)} {int(hh)} * * *"


def test_profile_file_exists():
    assert settings.profile_path().exists()
