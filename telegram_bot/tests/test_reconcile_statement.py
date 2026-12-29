from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from telegram_bot.scripts import reconcile_statement as script
from telegram_bot.storage import dynamodb
from telegram_bot.storage.models import Transaction

ENGLISH_HEADER = (
    'Date and time,Description,MCC,"Card currency amount, (USD)",Operation amount,Operation currency,'
    'Exchange rate,"Commission, (USD)","Cashback amount, (USD)",Balance'
)
UKRAINIAN_HEADER = (
    "Дата i час операції,Деталі операції,MCC,Сума в валюті картки (EUR),Сума в валюті операції,Валюта,"
    "Курс,Сума комісій (EUR),Сума кешбеку (EUR),Залишок"
)


def _statement_file(tmp_path: Path, rows: list[str], header: str = ENGLISH_HEADER) -> Path:
    path = tmp_path / "statement.csv"
    path.write_text("\n".join([header, *rows]) + "\n", encoding="utf-8")
    return path


def _bank_row(when: str, description: str, amount: str, balance: str) -> str:
    return f'"{when}",{description},5411,{amount},{amount},USD,—,—,—,{balance}'


def _tx(
    date_str: str, signed_minor: int, description: str = "Row", account: str = "bank_usd_1", **kw: Any
) -> Transaction:
    base: dict[str, Any] = {
        "tx_id": f"{date_str}{signed_minor}{description}",
        "date": date_str,
        "timestamp": f"{date_str}T00:00:00+00:00",
        "amount_minor": abs(signed_minor),
        "signed_amount_minor": signed_minor,
        "currency": "USD",
        "description": description,
        "category": "groceries",
        "category_display": "Продукти",
        "source_account": account,
    }
    base.update(kw)
    return Transaction(**base)


def test_parse_reads_newest_first_files_oldest_first_with_english_headers(tmp_path):
    path = _statement_file(
        tmp_path,
        [
            _bank_row("02.02.2026 10:00:00", "B", "-2.5", "97.5"),
            _bank_row("01.01.2026 10:00:00", "A", "100.0", "100.0"),
        ],
    )

    statement = script.parse_statement(path)

    assert statement.currency == "USD"
    assert [r.description for r in statement.rows] == ["A", "B"]
    assert statement.rows[1].date == "2026-02-02"
    assert statement.rows[1].amount_minor == -250
    assert statement.rows[1].balance_minor == 9_750


def test_parse_reads_ukrainian_headers(tmp_path):
    path = _statement_file(tmp_path, ['"01.01.2026 10:00:00",A,5411,-1.5,-1.5,EUR,—,—,—,10.0'], UKRAINIAN_HEADER)

    assert script.parse_statement(path).currency == "EUR"


def _statement(rows: list[tuple[str, str, int, int]]) -> script.Statement:
    return script.Statement(
        currency="USD",
        rows=[
            script.StatementRow(date=d, time="10:00:00", description=name, amount_minor=a, balance_minor=b)
            for d, name, a, b in rows
        ],
    )


def test_matching_rows_leave_no_gap():
    report = script.reconcile(_statement([("2026-01-05", "A", -100, 900)]), [_tx("2026-01-05", -100)], "bank_usd_1")

    assert report.final_gap_minor == 0
    assert report.matched == 1
    assert report.unmatched_statement == []
    assert report.unmatched_ledger == []


def test_date_slips_match_and_are_counted():
    report = script.reconcile(
        _statement([("2026-04-20", "A", -100, 900), ("2026-05-01", "B", -50, 850)]),
        [_tx("2026-04-23", -100), _tx("2026-05-01", -50)],
        "bank_usd_1",
    )

    assert report.matched == 2
    assert report.date_slips == 1
    assert report.final_gap_minor == 0


def test_a_slip_beyond_a_week_is_unmatched():
    report = script.reconcile(
        _statement([("2026-04-01", "A", -100, 900), ("2026-04-20", "B", -5, 895)]),
        [_tx("2026-04-15", -100), _tx("2026-04-20", -5)],
        "bank_usd_1",
    )

    assert len(report.unmatched_statement) == 1
    assert len(report.unmatched_ledger) == 1


def test_a_card_hold_with_its_cancellation_leaves_no_gap_but_is_listed():
    report = script.reconcile(
        _statement([("2026-01-30", "Bolt", -989, 9_011), ("2026-01-30", "Cancellation. Bolt", 989, 10_000)]),
        [],
        "bank_usd_1",
    )

    assert report.final_gap_minor == 0
    assert len(report.unmatched_statement) == 2


def test_rows_merged_in_the_ledger_leave_no_gap_but_are_listed():
    report = script.reconcile(
        _statement([("2026-04-13", "ATM", -408_00, 0)]),
        [_tx("2026-04-13", -400_00), _tx("2026-04-13", -8_00)],
        "bank_usd_1",
    )

    assert report.final_gap_minor == 0
    assert len(report.unmatched_ledger) == 2


def test_a_missing_ledger_row_is_the_gap_and_shows_in_its_month_onward():
    report = script.reconcile(
        _statement([("2026-01-05", "A", -100, 900), ("2026-02-05", "B", -50, 850), ("2026-03-05", "C", -7, 843)]),
        [_tx("2026-01-05", -100), _tx("2026-03-05", -7)],
        "bank_usd_1",
    )

    assert report.final_gap_minor == -50
    assert report.monthly_gap_minor == {"2026-01": 0, "2026-02": -50, "2026-03": -50}


def test_ledger_rows_far_from_the_statement_period_are_counted_but_not_in_the_gap():
    report = script.reconcile(
        _statement([("2026-02-05", "A", -100, 900)]),
        [_tx("2026-01-05", -7), _tx("2026-02-05", -100), _tx("2026-11-01", -9)],
        "bank_usd_1",
    )

    assert report.final_gap_minor == 0
    assert report.ledger_rows_before == 1
    assert report.ledger_rows_after == 1


def test_a_row_dated_just_before_the_statement_starts_still_matches():
    report = script.reconcile(_statement([("2026-02-05", "A", -100, 900)]), [_tx("2026-02-04", -100)], "bank_usd_1")

    assert report.matched == 1
    assert report.date_slips == 1
    assert report.final_gap_minor == 0
    assert report.ledger_rows_before == 0
    assert report.monthly_gap_minor == {"2026-02": 0}


def test_a_row_dated_just_after_the_statement_ends_still_matches():
    report = script.reconcile(_statement([("2026-02-05", "A", -100, 900)]), [_tx("2026-02-06", -100)], "bank_usd_1")

    assert report.matched == 1
    assert report.final_gap_minor == 0
    assert report.ledger_rows_after == 0


def test_a_slip_across_a_month_boundary_at_the_edge_keeps_the_statement_month():
    report = script.reconcile(_statement([("2026-02-01", "A", -100, 900)]), [_tx("2026-01-31", -100)], "bank_usd_1")

    assert report.monthly_gap_minor == {"2026-02": 0}


def test_an_unmatched_row_just_outside_the_period_is_not_a_gap():
    report = script.reconcile(
        _statement([("2026-02-05", "A", -100, 900)]), [_tx("2026-02-03", -7), _tx("2026-02-05", -100)], "bank_usd_1"
    )

    assert report.final_gap_minor == 0
    assert report.unmatched_ledger == []
    assert report.ledger_rows_before == 1


def test_errors_that_cancel_across_months_show_in_the_monthly_gap():
    report = script.reconcile(
        _statement([("2026-01-05", "A", -100, 900), ("2026-02-05", "B", -50, 850)]),
        [_tx("2026-01-05", -50), _tx("2026-02-05", -100)],
        "bank_usd_1",
    )

    assert report.final_gap_minor == 0
    assert report.monthly_gap_minor["2026-01"] == -50


def test_opening_balance_and_other_accounts_are_ignored():
    report = script.reconcile(
        _statement([("2026-01-05", "A", -100, 900)]),
        [
            _tx("2026-01-05", -100),
            _tx("2026-01-05", 5_000, category="opening_balance"),
            _tx("2026-01-05", -3, account="bank_eur_1"),
        ],
        "bank_usd_1",
    )

    assert report.final_gap_minor == 0
    assert report.unmatched_ledger == []


def test_balance_jump_without_a_row_is_reported_and_not_a_gap():
    report = script.reconcile(
        _statement([("2026-05-19", "A", -100, 900), ("2026-05-19", "B", -100, 30_800)]),
        [_tx("2026-05-19", -100, "A"), _tx("2026-05-19", -100, "B")],
        "bank_usd_1",
    )

    assert report.final_gap_minor == 0
    assert [jump.amount_minor for jump in report.balance_jumps] == [30_000]


def test_run_reads_live_rows_and_returns_zero_when_they_reconcile(dynamodb_table, tmp_path, capsys):
    dynamodb_table.put_item(Item=_tx("2026-01-05", -100).to_item(12345))
    dynamodb.set_balance(12345, "bank_usd_1", 900, "USD")
    path = _statement_file(tmp_path, [_bank_row("05.01.2026 10:00:00", "A", "-1.0", "9.0")])

    assert script.run(path, 12345, None) == 0

    out = capsys.readouterr().out
    assert "bank_usd_1" in out
    assert "Gap at the end of the statement: 0.00 USD" in out


def test_run_returns_one_when_a_gap_remains(dynamodb_table, tmp_path):
    path = _statement_file(tmp_path, [_bank_row("05.01.2026 10:00:00", "A", "-1.0", "9.0")])

    assert script.run(path, 12345, None) == 1


def test_run_writes_nothing(dynamodb_table, tmp_path):
    dynamodb_table.put_item(Item=_tx("2026-01-05", -100).to_item(12345))
    before = dynamodb_table.scan()["Items"]
    path = _statement_file(tmp_path, [_bank_row("05.01.2026 10:00:00", "A", "-1.0", "9.0")])

    script.run(path, 12345, None)

    assert dynamodb_table.scan()["Items"] == before


def test_unknown_account_override_is_refused(dynamodb_table, tmp_path):
    path = _statement_file(tmp_path, [_bank_row("05.01.2026 10:00:00", "A", "-1.0", "9.0")])

    with pytest.raises(script.StatementError):
        script.run(path, 12345, "not_an_account")


def test_an_account_in_another_currency_is_refused(dynamodb_table, tmp_path):
    path = _statement_file(tmp_path, [_bank_row("05.01.2026 10:00:00", "A", "-1.0", "9.0")])

    with pytest.raises(script.StatementError, match="UAH"):
        script.run(path, 12345, "bank_uah_1")


def test_parse_accepts_a_file_listed_oldest_first(tmp_path):
    path = _statement_file(
        tmp_path,
        [
            _bank_row("01.01.2026 10:00:00", "A", "100.0", "100.0"),
            _bank_row("02.02.2026 10:00:00", "B", "-2.5", "97.5"),
        ],
    )

    assert [r.description for r in script.parse_statement(path).rows] == ["A", "B"]


@pytest.mark.parametrize(
    "bad_row",
    [
        '"01.01.2026 10:00:00",A,5411,"-1,5",-1.5,USD,—,—,—,10.0',
        '"01.01.2026 10:00:00",A,5411,-1.5,-1.5,USD,—,—,—,—',
        '"01.01.2026 10:00:00",A',
        '"not a date",A,5411,-1.5,-1.5,USD,—,—,—,10.0',
    ],
)
def test_an_unreadable_row_is_reported_by_number(tmp_path, bad_row):
    path = _statement_file(tmp_path, [_bank_row("02.02.2026 10:00:00", "B", "-2.5", "97.5"), bad_row])

    with pytest.raises(script.StatementError, match="row 3"):
        script.parse_statement(path)


@pytest.mark.parametrize("content", ["", "just,some,other,csv\n1,2,3,4\n"])
def test_a_file_that_is_not_a_statement_is_refused(tmp_path, content):
    path = tmp_path / "statement.csv"
    path.write_text(content, encoding="utf-8")

    with pytest.raises(script.StatementError):
        script.parse_statement(path)


def test_main_exits_two_when_the_statement_cannot_be_read(tmp_path, capsys):
    path = tmp_path / "statement.csv"
    path.write_text("", encoding="utf-8")

    assert script.main([str(path), "--user-id", "12345"]) == 2

    assert "ERROR" in capsys.readouterr().err


def test_end_balance_line_ignores_rows_after_the_statement(dynamodb_table, tmp_path, capsys):
    dynamodb_table.put_item(Item=_tx("2026-01-05", -100).to_item(12345))
    dynamodb_table.put_item(Item=_tx("2026-03-01", -500).to_item(12345))
    dynamodb.set_balance(12345, "bank_usd_1", 400, "USD")
    path = _statement_file(tmp_path, [_bank_row("05.01.2026 10:00:00", "A", "-1.0", "9.0")])

    script.run(path, 12345, None)

    assert "Statement end minus stored balance: 0.00 USD" in capsys.readouterr().out


def test_start_line_is_omitted_when_ledger_rows_precede_the_statement(dynamodb_table, tmp_path, capsys):
    dynamodb_table.put_item(Item=_tx("2026-01-05", -100).to_item(12345))
    dynamodb_table.put_item(Item=_tx("2026-03-05", -7).to_item(12345))
    path = _statement_file(tmp_path, [_bank_row("05.03.2026 10:00:00", "A", "-0.07", "9.0")])

    script.run(path, 12345, None)

    out = capsys.readouterr().out
    assert "Statement start minus opening balance" not in out
    assert "Ledger rows before the statement starts: 1" in out


def test_balance_lookup_is_used_for_the_offset(dynamodb_table, tmp_path, capsys):
    dynamodb_table.put_item(Item=_tx("2026-01-05", -100).to_item(12345))
    dynamodb.set_balance(12345, "bank_usd_1", 900, "USD")
    path = _statement_file(tmp_path, [_bank_row("05.01.2026 10:00:00", "A", "-1.0", "209.0")])

    script.run(path, 12345, None)

    assert "Statement end minus stored balance: 200.00 USD" in capsys.readouterr().out
