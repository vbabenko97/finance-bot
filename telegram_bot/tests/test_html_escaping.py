"""Replies use Telegram's HTML mode, so text that came from the user or the table must be escaped."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from unittest.mock import patch

import pytest

from telegram_bot import handler
from telegram_bot.bot import conversation, formatters, scheduler
from telegram_bot.bot.commands import handle_delete_budget, handle_recurring, handle_set_budget
from telegram_bot.bot.commands.search import _parse_search_args
from telegram_bot.bot.formatters import SummaryStats
from telegram_bot.storage import dynamodb
from telegram_bot.storage.models import RecurringTemplate, Transaction

USER_ID = 99
RAW = "A<b>&C"
ESCAPED = "A&lt;b&gt;&amp;C"


def _assert_telegram_can_parse(text: str) -> None:
    without_markup = re.sub(r"</?(b|code)>|&(lt|gt|amp);", "", text)
    assert not re.search(r"[<>&]", without_markup), text


def _reply_contains_escaped(text: str) -> None:
    assert ESCAPED in text
    _assert_telegram_can_parse(text)


def _tx(description: str = RAW) -> Transaction:
    return Transaction(
        tx_id="tx-1",
        date="2026-04-10",
        timestamp="2026-04-10T12:00:00+00:00",
        amount_minor=1500,
        signed_amount_minor=-1500,
        currency="EUR",
        description=description,
        category="dining",
        category_display="Кафе та ресторани",
        source_account="bank_eur_1",
        mode="consumption",
        tx_type="expense",
    )


def _template(description: str = RAW) -> RecurringTemplate:
    return RecurringTemplate(
        recur_id="rcr1",
        description=description,
        amount_minor=120_000,
        currency="EUR",
        category="home",
        category_display="Дім",
        source_account="bank_eur_2",
        mode="consumption",
        tx_type="expense",
        schedule="monthly",
        schedule_day=1,
        next_run_date="2026-04-01",
        active=True,
        tags=[],
    )


def test_escape_keeps_quotes_and_plain_text():
    assert formatters.escape_html('Кафе "Мрія"') == 'Кафе "Мрія"'
    assert formatters.escape_html(RAW) == ESCAPED


def test_confirmation():
    _reply_contains_escaped(formatters.format_confirmation(_tx()))


def test_history_entry():
    _reply_contains_escaped(formatters.format_history_entry(_tx(), 1))


def test_search_results_escape_the_query_and_the_rows():
    text = formatters.format_search_results([_tx()], 1, {"text": RAW})
    assert text.count(ESCAPED) == 2
    _assert_telegram_can_parse(text)


def test_summary_merchants():
    stats = SummaryStats(month="2026-03", spend_minor=120_000, income_minor=0, top_merchants=[(RAW, 40_000)])
    _reply_contains_escaped(formatters.format_summary(stats))


@pytest.mark.parametrize(
    "args",
    [
        f"-c {RAW}",
        f"-a {RAW}",
        f"-t {RAW.replace('A', '').replace('b', '').replace('C', '')}",
        f"-{RAW}",
    ],
)
def test_search_errors_echo_input_safely(args):
    _, error = _parse_search_args(args)
    assert error
    _assert_telegram_can_parse(error)


@patch("telegram_bot.bot.telegram_api.send_message")
def test_unknown_budget_category(mock_send, dynamodb_table):
    handle_set_budget("token", 123, USER_ID, f"/set_budget {RAW} 100", {})
    _reply_contains_escaped(mock_send.call_args[0][2])


@patch("telegram_bot.bot.telegram_api.send_message")
def test_delete_budget_that_does_not_exist(mock_send, dynamodb_table):
    handle_delete_budget("token", 123, USER_ID, f"/delete_budget {RAW}", {})
    _reply_contains_escaped(mock_send.call_args[0][2])


@patch("telegram_bot.bot.telegram_api.send_message")
def test_recurring_list(mock_send, dynamodb_table):
    dynamodb.put_recurring_template(USER_ID, _template())
    handle_recurring("token", 123, USER_ID, "/recurring", {})
    _reply_contains_escaped(mock_send.call_args[0][2])


@patch("telegram_bot.bot.telegram_api.send_message")
def test_recurring_add_echoes_the_description_safely(mock_send, dynamodb_table):
    handle_recurring("token", 123, USER_ID, f"/recurring add monthly 1 100 EUR home {RAW}", {})
    text = mock_send.call_args[0][2]
    assert "Added recurring template" in text, text
    _reply_contains_escaped(text)


@pytest.mark.parametrize("action", ["pause", "delete"])
@patch("telegram_bot.bot.telegram_api.send_message")
def test_recurring_unknown_id(mock_send, action, dynamodb_table):
    handle_recurring("token", 123, USER_ID, f"/recurring {action} {RAW}", {})
    _reply_contains_escaped(mock_send.call_args[0][2])


def test_conversation_summary():
    _reply_contains_escaped(conversation._build_summary({"description": RAW, "amount": "5", "currency": "EUR"}))


def test_edit_preview_escapes_each_value_once():
    text = conversation._build_edit_preview(_tx(), replace(_tx(), description="X&Y"), "description")
    assert f"Description: {ESCAPED} → X&amp;Y" in text
    assert "&amp;amp;" not in text
    _assert_telegram_can_parse(text)


def test_updated_message():
    _reply_contains_escaped(conversation._build_updated_message(_tx()))


@patch("telegram_bot.bot.telegram_api.send_message_with_keyboard")
def test_booked_recurring_notice(mock_send):
    scheduler._notify_recurring_booked("token", 123, _tx(), _template())
    _reply_contains_escaped(mock_send.call_args[0][2])


@pytest.mark.parametrize(
    "message",
    [
        json.dumps({"AlarmName": RAW, "NewStateValue": "ALARM", "NewStateReason": "1 > 0"}),
        f"not json {RAW}",
    ],
)
@patch("telegram_bot.bot.telegram_api.send_message")
def test_forwarded_alarm_keeps_its_bold_title(mock_send, message):
    event = {"Records": [{"Sns": {"Subject": "Alarm", "Message": message}}]}
    with patch.object(handler, "_get_bot_token", return_value="token"):
        handler._handle_sns_event(event)
    text = mock_send.call_args[0][2]
    assert "<b>" in text
    _assert_telegram_can_parse(text)
