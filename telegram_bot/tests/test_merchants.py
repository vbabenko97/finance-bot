from __future__ import annotations

from unittest.mock import patch

import pytest

from telegram_bot.config.merchants import MERCHANT_ALIASES, canonical_merchant, report_name
from telegram_bot.storage.models import Transaction


def test_alias_collapses_latin_to_canonical() -> None:
    assert canonical_merchant("mcdonalds") == "McDonald's"


def test_alias_collapses_cyrillic_to_canonical() -> None:
    assert canonical_merchant("Макдональдс") == "McDonald's"


def test_alias_is_case_insensitive() -> None:
    assert canonical_merchant("MCDONALDS") == "McDonald's"
    assert canonical_merchant("McDonalds") == "McDonald's"


def test_alias_strips_whitespace() -> None:
    assert canonical_merchant("  Макдональдс  ") == "McDonald's"


def test_unaliased_returns_original_stripped() -> None:
    assert canonical_merchant("  Billa ") == "Billa"


@pytest.mark.parametrize(
    ("description", "subcategory", "expected"),
    [
        ("Plus", "Example Cloud", "Example Cloud — Plus"),
        ("Premium", "Example Music", "Example Music — Premium"),
        ("premium", "Example Video", "Example Video — premium"),
        ("Pro", "Example Studio", "Example Studio — Pro"),
        ("Max 20x", "Example Service", "Example Service — Max 20x"),
        ("Max", "Example Service", "Example Service — Max"),
    ],
)
def test_report_name_joins_service_and_plan(description: str, subcategory: str, expected: str) -> None:
    assert report_name(description, "subscriptions", subcategory) == expected


@pytest.mark.parametrize(
    ("description", "subcategory", "expected"),
    [
        ("Example Gym", "Спорт", "Example Gym"),
        ("Example Phone", "Телефон", "Example Phone"),
        ("Example Store", "Телефон", "Example Store"),
        ("Інтернет", "Example Phone", "Інтернет"),
        ("Example Cloud", "", "Example Cloud"),
    ],
)
def test_report_name_keeps_subscriptions_that_already_name_the_service(
    description: str, subcategory: str, expected: str
) -> None:
    assert report_name(description, "subscriptions", subcategory) == expected


def test_report_name_keeps_a_plan_without_a_recorded_service() -> None:
    assert report_name("Premium", "subscriptions", "") == "Premium"


def test_report_name_ignores_plan_words_outside_subscriptions() -> None:
    assert report_name("Plus", "groceries", "Магазин") == "Plus"
    assert report_name("Оренда", "home", "Квартира") == "Оренда"


def test_report_name_still_applies_aliases() -> None:
    assert report_name("Макдональдс", "dining", "Фастфуд") == "McDonald's"


def test_summary_separates_services_that_share_a_plan_name() -> None:
    from telegram_bot.bot.commands import handle_summary

    def row(tx_id: str, amount_minor: int, subcategory: str) -> Transaction:
        return Transaction(
            tx_id=tx_id,
            date="2026-03-10",
            timestamp="2026-03-10T12:00:00+00:00",
            amount_minor=amount_minor,
            signed_amount_minor=-amount_minor,
            currency="EUR",
            description="Premium",
            category="subscriptions",
            category_display="Підписки",
            subcategory=subcategory,
            source_account="bank_eur_2",
        )

    with (
        patch("telegram_bot.bot.telegram_api.send_message") as send,
        patch("telegram_bot.bot.commands._load_fx_rates", return_value={"USD": 1.0, "EUR": 0.92}),
        patch(
            "telegram_bot.storage.dynamodb.get_all_transactions",
            return_value=[row("a", 1_000, "Example Video"), row("b", 500, "Example Music")],
        ),
    ):
        handle_summary("token", 123, 456, "/summary 2026-03", {})

    text = send.call_args[0][2]
    assert "Example Video — Premium: 10 EUR" in text
    assert "Example Music — Premium: 5 EUR" in text


def test_empty_input_returns_empty() -> None:
    assert canonical_merchant("") == ""
    assert canonical_merchant("   ") == ""


def test_alias_keys_are_lowercase() -> None:
    # The lookup lowercases the input, so all keys must be lowercase or they'll
    # never match.
    for key in MERCHANT_ALIASES:
        assert key == key.lower(), f"non-lowercase alias key: {key!r}"
