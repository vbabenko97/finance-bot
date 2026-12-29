"""Refunds reduce spending in every report: /summary, and the tracker's flows()."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from telegram_bot.bot.formatters import SummaryStats, format_summary
from telegram_bot.bot.quick_add import parse_quick_add_detailed
from telegram_bot.config.categories import CATEGORIES, CATEGORY_BUCKET, SPENDING_OFFSET_CATEGORIES, infer_category
from telegram_bot.storage.models import Transaction
from tools.tracker import server

_FX_RATES = {"USD": 1.0, "EUR": 0.92}
_INDEX_HTML = Path(__file__).resolve().parents[2] / "tools" / "tracker" / "index.html"

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


def _tx(category: str, amount_minor: int, date_str: str = "2026-03-10", description: str = "Row") -> Transaction:
    mode = CATEGORIES[category]["mode"]
    tx_type = "expense" if mode == "consumption" else "income"
    return Transaction(
        tx_id=f"{category}-{amount_minor}",
        date=date_str,
        timestamp=f"{date_str}T12:00:00+00:00",
        amount_minor=amount_minor,
        signed_amount_minor=-amount_minor if tx_type == "expense" else amount_minor,
        currency="EUR",
        description=description,
        category=category,
        category_display=CATEGORIES[category]["display_name"],
        source_account="bank_eur_2",
        mode=mode,
        tx_type=tx_type,
    )


def _summary(txs: list[Transaction], month: str = "2026-03") -> str:
    from telegram_bot.bot.commands import handle_summary

    with (
        patch("telegram_bot.bot.telegram_api.send_message") as send,
        patch("telegram_bot.bot.commands._load_fx_rates", return_value=_FX_RATES),
        patch("telegram_bot.storage.dynamodb.get_all_transactions", return_value=txs),
    ):
        handle_summary("token", 123, 456, f"/summary {month}", {})
    return send.call_args[0][2]


def test_only_refund_offsets_spending():
    assert {"refund"} == SPENDING_OFFSET_CATEGORIES
    assert set(CATEGORIES) >= SPENDING_OFFSET_CATEGORIES


# --- /summary -------------------------------------------------------------------


@pytest.mark.parametrize("description", ["Приклад", "Часткове повернення", "Повернення товару"])
def test_summary_subtracts_purchase_refunds_and_reimbursements_from_spend(description):
    text = _summary([_tx("groceries", 100_000), _tx("salary", 200_000), _tx("refund", 10_000, description=description)])

    assert "Spend: 900 EUR" in text
    assert "Income: 2,000 EUR" in text
    assert "Net: +1,100 EUR" in text
    assert "Refunds: 100 EUR (gross spend 1,000 EUR)" in text


def test_summary_nets_a_returned_deposit_against_the_payment():
    text = _summary(
        [_tx("home", 2_000, description="Example deposit"), _tx("refund", 2_000, description="Example deposit")]
    )

    assert "Spend: 0 EUR" in text
    assert "Income: 0 EUR" in text
    assert "Refunds: 20 EUR (gross spend 20 EUR)" in text


def test_summary_keeps_cashback_as_income():
    text = _summary([_tx("groceries", 100_000), _tx("cashback", 5_000)])

    assert "Spend: 1,000 EUR" in text
    assert "Income: 50 EUR" in text
    assert "Refunds" not in text


def test_summary_ignores_movement_rows():
    text = _summary([_tx("groceries", 100_000), _tx("internal_transfer", 50_000), _tx("cash_deposit", 40_000)])

    assert "Spend: 1,000 EUR" in text
    assert "Income: 0 EUR" in text


def test_summary_previous_month_comparison_uses_net_spend():
    txs = [
        _tx("groceries", 100_000, "2026-02-10"),
        _tx("refund", 40_000, "2026-02-12"),
        _tx("groceries", 60_000, "2026-03-10"),
    ]

    assert "vs February (600 EUR): +0 EUR" in _summary(txs)


def test_summary_counts_a_previous_month_with_only_refunds():
    txs = [_tx("refund", 40_000, "2026-02-12"), _tx("groceries", 60_000, "2026-03-10")]

    assert "vs February (-400 EUR)" in _summary(txs)


def test_summary_keeps_categories_and_merchants_gross():
    text = _summary(
        [_tx("groceries", 100_000, description="Example Market"), _tx("refund", 10_000, description="Повернення")]
    )

    assert "Example Market: 1,000 EUR" in text
    assert CATEGORIES["refund"]["display_name"] not in text
    assert "Повернення:" not in text


def test_summary_of_a_month_with_only_a_refund_shows_negative_spend():
    text = _summary([_tx("refund", 10_000)])

    assert "No activity" not in text
    assert "Spend: -100 EUR" in text
    assert "Net: +100 EUR" in text


def test_format_summary_hides_the_refund_line_without_refunds():
    assert "Refunds" not in format_summary(SummaryStats(month="2026-03", spend_minor=100_000, income_minor=0))


def _pace_stats(spend_minor: int, refund_minor: int) -> SummaryStats:
    return SummaryStats(
        month="2026-03",
        spend_minor=spend_minor,
        income_minor=0,
        refund_minor=refund_minor,
        is_current_month=True,
        day_of_month=10,
        days_in_month=31,
        prev_month_spend_minor=100_000,
        prev_month_label="February",
    )


def test_pace_projects_gross_spending_and_subtracts_a_refund_once():
    # 400 EUR spent by day 10 and one 300 EUR refund: 1,240 projected, less the 300 received.
    text = format_summary(_pace_stats(spend_minor=10_000, refund_minor=30_000))

    assert "Pace: projected 940 EUR" in text
    assert "on track" in text


def test_pace_still_shows_when_refunds_exceed_spending_so_far():
    text = format_summary(_pace_stats(spend_minor=-20_000, refund_minor=30_000))

    assert "Pace: projected 10 EUR" in text


def test_pace_is_unchanged_without_refunds():
    assert "Pace: projected 1,240 EUR" in format_summary(_pace_stats(spend_minor=40_000, refund_minor=0))


def test_spend_never_prints_a_negative_zero():
    text = format_summary(SummaryStats(month="2026-03", spend_minor=-40, income_minor=0, refund_minor=40))

    assert "Spend: 0 EUR" in text


def test_summary_counts_a_refund_row_whatever_its_mode():
    text = _summary([replace(_tx("refund", 10_000), mode="movement")])

    assert "No activity" not in text
    assert "Spend: -100 EUR" in text


@pytest.mark.parametrize("description", ["Повернення за товар", "повернення", "Refund example"])
def test_income_described_as_a_refund_is_filed_under_refund(description):
    assert infer_category(description, "income") == "refund"


def test_refund_keyword_does_not_affect_spending_rows():
    assert infer_category("Повернення", "consumption") == "unknown"


def test_income_command_stays_out_of_income_when_described_as_a_refund():
    parsed = parse_quick_add_detailed("100 EUR Повернення за товар", tx_type="income")

    assert parsed.transaction is not None
    text = _summary([replace(parsed.transaction, date="2026-03-10")])
    assert "Income: 0 EUR" in text
    assert "Spend: -100 EUR" in text


# --- tracker flows() ------------------------------------------------------------


def _row(category: str, amount_minor: int) -> dict[str, Any]:
    mode = CATEGORIES[category]["mode"]
    signed = -amount_minor if mode == "consumption" else amount_minor
    return {"category": category, "mode": mode, "signed_amount_minor": signed, "currency": "EUR"}


def _flows(rows: list[dict[str, Any]]) -> dict[str, float]:
    html = _INDEX_HTML.read_text(encoding="utf-8")
    function = re.search(r"^function flows\(pred\) \{.*?^\}$", html, re.MULTILINE | re.DOTALL)
    assert function, "flows() not found in index.html"
    data = {"categories": server._categories_payload(), "buckets": CATEGORY_BUCKET, "transactions": rows}
    script = (
        f"const DATA = {json.dumps(data)};\n"
        "const toEur = (minor) => minor / 100;\n"
        f"{function.group(0)}\n"
        "console.log(JSON.stringify(flows(() => true)));"
    )
    result = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True, timeout=30)
    return json.loads(result.stdout)


@needs_node
def test_flows_subtracts_refunds_from_spending_only():
    f = _flows([_row("groceries", 100_000), _row("dining", 50_000), _row("salary", 200_000), _row("refund", 10_000)])

    assert f["income"] == 2_000
    assert f["refunds"] == 100
    assert f["gross"] == 1_500
    assert f["spend"] == 1_400
    assert f["net"] == 600


@needs_node
def test_flows_nets_a_reimbursement_against_a_shared_meal():
    f = _flows([_row("dining", 8_000), _row("refund", 3_000)])

    assert f["spend"] == 50
    assert f["income"] == 0


@needs_node
def test_flows_nets_a_returned_deposit_against_the_payment():
    f = _flows([_row("home", 2_000), _row("refund", 2_000)])

    assert f["spend"] == 0
    assert f["net"] == 0
    assert f["income"] == 0


@needs_node
def test_flows_keeps_cashback_as_income_and_ignores_movement():
    f = _flows([_row("cashback", 5_000), _row("internal_transfer", 40_000), _row("loan_out", 30_000)])

    assert f["income"] == 50
    assert f["refunds"] == 0
    assert f["spend"] == 0


@needs_node
def test_rule_needs_and_wants_stay_gross_so_shares_exceed_income_by_the_refunds():
    f = _flows([_row("groceries", 100_000), _row("dining", 50_000), _row("salary", 200_000), _row("refund", 10_000)])

    assert f["needs"] == 1_000
    assert f["wants"] == 500
    assert f["needs"] + f["wants"] + f["net"] == f["income"] + f["refunds"]


def test_categories_payload_marks_only_the_offset_categories():
    payload = server._categories_payload()

    assert payload["refund"]["offsets_spending"] is True
    assert not any(c["offsets_spending"] for cid, c in payload.items() if cid != "refund")
