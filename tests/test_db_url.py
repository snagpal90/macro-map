from pipeline.db import clean_url, describe_url_problem

GOOD = "postgresql://postgres.abc:Pass123@aws-0-us-east-1.pooler.supabase.com:5432/postgres"


def test_clean_and_check():
    assert clean_url(f"  `{GOOD}`\n") == GOOD
    assert clean_url(f"DATABASE_URL={GOOD}") == GOOD
    assert describe_url_problem(GOOD) is None
    assert "brackets" in describe_url_problem(GOOD.replace("Pass123", "[YOUR-PASSWORD]"))
    assert "postgresql://" in describe_url_problem("postgres.abc:Pass@host:5432/postgres")
    assert "6543" in describe_url_problem(GOOD.replace(":5432/", ":6543/"))
