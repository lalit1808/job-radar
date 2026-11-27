from tiers import is_excluded_title, job_tier


def test_pure_engineering_titles_excluded():
    for t in ["Senior Backend Developer", "DevOps Engineer", "Java Developer", "Full-Stack Engineer", "SRE"]:
        assert is_excluded_title(t), t


def test_data_titles_kept():
    for t in ["Data Analyst", "Analytics Engineer", "BI Developer", "Machine Learning Engineer", "Data Platform Engineer"]:
        assert not is_excluded_title(t), t


def test_always_exclude_wins_over_keep():
    assert is_excluded_title("Backend Data Engineer")


def test_tiers():
    assert job_tier(5, 0.1, "Data Analyst", "X", "") == 1
    assert job_tier(0, 0.9, "Something", "X", "") == 1
    assert job_tier(0, 0.1, "Ops Lead", "Shop", "", "we run an online shop marketplace") == 2
    assert job_tier(0, 0.1, "Ops Lead", "Bank", "", "") == 3
