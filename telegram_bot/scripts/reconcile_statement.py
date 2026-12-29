#!/usr/bin/env python3
"""Compare a ten-column bank CSV statement with the ledger. Reads only; writes nothing.

The check that matters is the gap: the statement's net movement minus the net of the
ledger rows that belong to it. Stored balances cannot show a wrong transaction list,
because every row moves its balance by the same amount. The gap is reported cumulatively
by month, so the month where it first appears points at the error.

Rows are matched by exact amount, at most a week apart, including ledger rows dated just
outside the statement. Unmatched rows are listed for review, and they do not all mean an
error: a card hold with its cancellation has no ledger row, and one ATM withdrawal is
often two ledger rows, the cash and the fee. Those leave no gap. A jump in the statement
balance with no row behind it is reported apart, because it usually means a change in the
card's credit limit.

Limits to keep in mind:

- Read the monthly figures too, because the exit code follows only the final gap. A card
  hold cancelled the next month leaves a real month-end gap, so a non-zero month is not
  always an error, and two errors that cancel across months leave a final gap of zero.
- Export the statement after the last day you want to check. A ledger row dated on the
  statement's last day but made after the export shows as a gap.
- Matching takes the closest date first, so it can leave two rows unmatched that another
  pairing would match. The gap does not depend on the pairing.

Usage:
    python -m telegram_bot.scripts.reconcile_statement STATEMENT.csv [--account ID] [--user-id N]

Without --account the script uses DEFAULT_ACCOUNTS for the statement currency.
Exits 0 with no gap at the end of the statement, 1 with a gap, 2 if the check could not run.
"""

from __future__ import annotations

import argparse
import csv
import os
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from itertools import pairwise
from pathlib import Path

from botocore.exceptions import BotoCoreError, ClientError

from telegram_bot.config.accounts import ACCOUNTS, DEFAULT_ACCOUNTS
from telegram_bot.scripts._common import DEFAULT_USER_ID, require_user_id
from telegram_bot.storage import dynamodb
from telegram_bot.storage.models import MINOR_UNIT_FACTOR, Transaction, format_amount

REGION = "eu-central-1"
MATCH_WINDOWS_DAYS = (0, 1, 3, 7)
OPENING_CATEGORY = "opening_balance"
_DATETIME = re.compile(r"(\d{2})\.(\d{2})\.(\d{4})\s*(\d{2}:\d{2}:\d{2})?")


class StatementError(Exception):
    """The statement cannot be read, or does not fit the account."""


@dataclass(frozen=True)
class StatementRow:
    date: str
    time: str
    description: str
    amount_minor: int
    balance_minor: int


@dataclass(frozen=True)
class Statement:
    currency: str
    rows: list[StatementRow]


@dataclass(frozen=True)
class BalanceJump:
    date: str
    time: str
    amount_minor: int


@dataclass
class Report:
    account: str
    matched: int = 0
    date_slips: int = 0
    ledger_rows_before: int = 0
    ledger_rows_after: int = 0
    net_after_minor: int = 0
    final_gap_minor: int = 0
    monthly_gap_minor: dict[str, int] = field(default_factory=dict)
    unmatched_statement: list[StatementRow] = field(default_factory=list)
    unmatched_ledger: list[Transaction] = field(default_factory=list)
    balance_jumps: list[BalanceJump] = field(default_factory=list)


def _to_minor(text: str, currency: str) -> int:
    return int((Decimal(text.strip()) * MINOR_UNIT_FACTOR[currency]).to_integral_value())


def parse_statement(path: Path) -> Statement:
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = [row for row in csv.reader(f) if row]
    header, body = (rows[0], rows[1:]) if rows else ([], [])
    found = re.search(r"\((\w+)\)", header[3]) if len(header) >= 10 else None
    if found is None or found.group(1) not in MINOR_UNIT_FACTOR or not body:
        raise StatementError(f"{path} does not look like a supported statement with rows.")
    currency = found.group(1)

    parsed: list[StatementRow] = []
    # The bank lists the newest row first. Reversing keeps its order inside one second,
    # and the sort then also accepts a file listed the other way round.
    for number, row in reversed(list(enumerate(body, start=2))):
        try:
            moment = _DATETIME.match(row[0].strip())
            if moment is None:
                raise StatementError(f"Cannot read the date on row {number} of {path}.")
            parsed.append(
                StatementRow(
                    date=f"{moment[3]}-{moment[2]}-{moment[1]}",
                    time=moment[4] or "",
                    description=" ".join(row[1].split()),
                    amount_minor=_to_minor(row[3], currency),
                    balance_minor=_to_minor(row[9], currency),
                )
            )
        except (IndexError, InvalidOperation) as exc:
            raise StatementError(f"Cannot read row {number} of {path}.") from exc
    parsed.sort(key=lambda row: (row.date, row.time))
    return Statement(currency=currency, rows=parsed)


def _days_apart(a: str, b: str) -> int:
    return abs((date.fromisoformat(a) - date.fromisoformat(b)).days)


def reconcile(statement: Statement, transactions: Sequence[Transaction], account: str) -> Report:
    rows = statement.rows
    start, end = rows[0].date, rows[-1].date
    ledger = [tx for tx in transactions if tx.source_account == account and tx.category != OPENING_CATEGORY]
    period = [tx for tx in ledger if start <= tx.date <= end]
    before = [tx for tx in ledger if tx.date < start]
    after = [tx for tx in ledger if tx.date > end]
    report = Report(
        account=account,
        ledger_rows_before=len(before),
        ledger_rows_after=len(after),
        net_after_minor=sum(tx.signed_amount_minor for tx in after),
    )

    # A row just outside the statement can still be its row, dated a few days off.
    reach = MATCH_WINDOWS_DAYS[-1]
    near_start = [tx for tx in before if _days_apart(tx.date, start) <= reach]
    near_end = [tx for tx in after if _days_apart(tx.date, end) <= reach]
    matched_outside: list[tuple[str, int]] = []

    unmatched_rows = list(rows)
    unmatched_txs = [*near_start, *period, *near_end]
    for window in MATCH_WINDOWS_DAYS:
        still_unmatched: list[StatementRow] = []
        for row in unmatched_rows:
            candidates = [
                tx
                for tx in unmatched_txs
                if tx.signed_amount_minor == row.amount_minor and _days_apart(tx.date, row.date) <= window
            ]
            if not candidates:
                still_unmatched.append(row)
                continue
            best = min(candidates, key=lambda tx: _days_apart(tx.date, row.date))
            unmatched_txs.remove(best)
            report.matched += 1
            report.date_slips += best.date != row.date
            if best.date < start:
                report.ledger_rows_before -= 1
                matched_outside.append((row.date[:7], best.signed_amount_minor))
            elif best.date > end:
                report.ledger_rows_after -= 1
                report.net_after_minor -= best.signed_amount_minor
                matched_outside.append((row.date[:7], best.signed_amount_minor))
        unmatched_rows = still_unmatched
    report.unmatched_statement = unmatched_rows
    report.unmatched_ledger = [tx for tx in unmatched_txs if start <= tx.date <= end]

    cumulative = 0
    for month in sorted({row.date[:7] for row in rows} | {tx.date[:7] for tx in period}):
        cumulative += sum(row.amount_minor for row in rows if row.date[:7] == month)
        cumulative -= sum(tx.signed_amount_minor for tx in period if tx.date[:7] == month)
        cumulative -= sum(amount for matched_month, amount in matched_outside if matched_month == month)
        report.monthly_gap_minor[month] = cumulative
    report.final_gap_minor = cumulative

    for previous, current in pairwise(rows):
        jump = current.balance_minor - previous.balance_minor - current.amount_minor
        if jump:
            report.balance_jumps.append(BalanceJump(current.date, current.time, jump))
    return report


def _print_report(
    statement: Statement, report: Report, transactions: Sequence[Transaction], balance: int | None
) -> None:
    currency = statement.currency
    rows = statement.rows
    print(f"Account: {report.account} ({currency})")
    print(f"Statement: {len(rows)} rows, {rows[0].date} to {rows[-1].date}")
    print(f"Matched by amount: {report.matched} rows, {report.date_slips} of them on a different date")
    print(f"Ledger rows before the statement starts: {report.ledger_rows_before}")
    print(f"Ledger rows after the statement ends: {report.ledger_rows_after}")
    print()

    # The opening balance only compares with a statement that starts before any ledger row.
    if not report.ledger_rows_before:
        opening = sum(
            tx.signed_amount_minor
            for tx in transactions
            if tx.source_account == report.account and tx.category == OPENING_CATEGORY
        )
        implied_start = rows[0].balance_minor - rows[0].amount_minor
        print(f"Statement start minus opening balance: {format_amount(implied_start - opening, currency)}")
    if balance is None:
        print("Statement end minus stored balance: no stored balance")
    else:
        balance_at_end = balance - report.net_after_minor
        print(f"Statement end minus stored balance: {format_amount(rows[-1].balance_minor - balance_at_end, currency)}")
    for jump in report.balance_jumps:
        print(f"Balance jump with no row: {jump.date} {jump.time} {format_amount(jump.amount_minor, currency)}")
    print()

    print("Gap by month end (statement minus ledger, cumulative):")
    for month, gap in report.monthly_gap_minor.items():
        print(f"  {month}  {format_amount(gap, currency)}")
    print()

    print(f"Only in the statement ({len(report.unmatched_statement)}):")
    for row in report.unmatched_statement:
        print(f"  {row.date} {row.time}  {format_amount(row.amount_minor, currency):>16}  {row.description}")
    print(f"Only in the ledger ({len(report.unmatched_ledger)}):")
    for tx in sorted(report.unmatched_ledger, key=lambda t: t.timestamp):
        print(
            f"  {tx.date}  {format_amount(tx.signed_amount_minor, currency):>16}  {tx.category}  {tx.description}  {tx.tx_id}"
        )
    print()
    print(f"Gap at the end of the statement: {format_amount(report.final_gap_minor, currency)}")


def run(path: Path, user_id: int, account: str | None) -> int:
    statement = parse_statement(path)
    account_id = account or DEFAULT_ACCOUNTS.get(statement.currency)
    if account_id is None:
        raise StatementError(f"Specify --account for {statement.currency}.")
    if account_id not in ACCOUNTS:
        raise StatementError(f"Unknown account {account_id!r}.")
    if ACCOUNTS[account_id][1] != statement.currency:
        raise StatementError(
            f"{account_id} is in {ACCOUNTS[account_id][1]}, but the statement is in {statement.currency}."
        )

    transactions = dynamodb.get_all_transactions(user_id)
    balances = {b.account_id: b.balance_minor for b in dynamodb.get_balances(user_id)}
    report = reconcile(statement, transactions, account_id)
    _print_report(statement, report, transactions, balances.get(account_id))
    return 1 if report.final_gap_minor else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compare a ten-column bank CSV statement with the ledger. Read-only.")
    parser.add_argument("statement", type=Path, help="Path to the ten-column bank CSV statement")
    parser.add_argument("--account", help="Account id, defaults to the configured account for the statement currency")
    parser.add_argument("--user-id", type=int, default=DEFAULT_USER_ID, help="Telegram user id")
    args = parser.parse_args(argv)
    require_user_id(args.user_id)

    os.environ.setdefault("AWS_DEFAULT_REGION", REGION)
    try:
        return run(args.statement, args.user_id, args.account)
    except StatementError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except (BotoCoreError, ClientError) as exc:
        print(f"ERROR: failed to read DynamoDB (check AWS credentials and region): {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
