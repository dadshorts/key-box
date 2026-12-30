import pytest

from keybox.core import naming


@pytest.mark.parametrize(
    "name", ["OPENAI_API_KEY", "SUPABASE_DB_URL", "TRAVEL_ADMIN_TOKEN", "A_1", "K2_SO_4"]
)
def test_spec_examples_are_valid(name):
    assert naming.is_valid(name)


@pytest.mark.parametrize(
    "name",
    ["openai_api_key", "OPENAI", "OPENAI_", "_OPENAI_KEY", "OPENAI__KEY", "1OPENAI_KEY",
     "OPENAI-KEY", "OPENAI KEY", "", "OPENAI_KEY\n", "ÖPENAI_KEY"],
)
def test_bad_names_are_rejected(name):
    assert not naming.is_valid(name)


def test_spec_suggestion_example():
    assert naming.suggest("openai key") == "OPENAI_KEY"


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("openaiApiKey", "OPENAI_API_KEY"),
        ("stripe-secret", "STRIPE_SECRET"),
        ("  my.db url ", "MY_DB_URL"),
        ("token", "TOKEN_KEY"),
        ("2fa code", "KEY_2FA_CODE"),
    ],
)
def test_suggestions_are_valid_names(raw, expected):
    assert naming.suggest(raw) == expected
    assert naming.is_valid(expected)


def test_single_part_name_takes_the_folder_as_prefix():
    assert naming.suggest("TOKEN", prefix="travelapp") == "TRAVELAPP_TOKEN"


def test_nothing_usable_gives_none():
    assert naming.suggest("!!!") is None
