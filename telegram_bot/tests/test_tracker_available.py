"""The tracker header separates money that can be spent from money held elsewhere."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from telegram_bot.config.accounts import ACCOUNTS, ARCHIVED_ACCOUNTS, ILLIQUID_ACCOUNTS
from tools.tracker import server

_INDEX_HTML = Path(__file__).resolve().parents[2] / "tools" / "tracker" / "index.html"

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


def _totals(balances: dict[str, int]) -> dict[str, object]:
    html = _INDEX_HTML.read_text(encoding="utf-8")
    function = re.search(r"^function balanceTotals\(\) \{.*?^\}$", html, re.MULTILINE | re.DOTALL)
    assert function, "balanceTotals() not found in index.html"
    rows = [{"account_id": a, "balance_minor": b, "currency": ACCOUNTS[a][1]} for a, b in balances.items()]
    data = {"accounts": server._accounts_payload(), "balances": rows}
    script = (
        f"const DATA = {json.dumps(data)};\n"
        'const toEur = (minor, cur) => cur === "USDC" ? null : minor / 100;\n'
        f"{function.group(0)}\n"
        "const t = balanceTotals();\n"
        "console.log(JSON.stringify({ ...t, skipped: [...t.skipped] }));"
    )
    result = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True, timeout=30)
    return json.loads(result.stdout)


def test_only_the_fixed_deposit_is_illiquid():
    assert {"fixed_eur"} == ILLIQUID_ACCOUNTS
    assert set(ACCOUNTS) >= ILLIQUID_ACCOUNTS
    assert not ILLIQUID_ACCOUNTS & ARCHIVED_ACCOUNTS


def test_accounts_payload_marks_illiquid_accounts():
    payload = server._accounts_payload()

    assert payload["fixed_eur"]["illiquid"] is True
    assert payload["bank_eur_2"]["illiquid"] is False
    assert payload["loans_eur"]["illiquid"] is False


@needs_node
def test_available_excludes_the_deposit_but_net_worth_keeps_it():
    t = _totals({"bank_eur_2": 10_000, "cash_eur": 5_000, "fixed_eur": 20_000, "loans_eur": -40_000})

    assert t["assets"] == 350
    assert t["debts"] == -400
    assert t["net"] == -50
    assert t["available"] == 150


@needs_node
def test_available_does_not_subtract_debts():
    t = _totals({"bank_eur_2": 10_000, "loans_eur": -40_000})

    assert t["available"] == 100


@needs_node
def test_archived_accounts_stay_out_of_every_figure():
    t = _totals({"closed_usd": 90_000, "bank_eur_2": 10_000})

    assert t["assets"] == 100
    assert t["available"] == 100


@needs_node
def test_a_currency_without_a_rate_is_reported_and_skipped():
    t = _totals({"bank_eur_2": 10_000, "crypto_usdc": 100})

    assert t["available"] == 100
    assert t["skipped"] == ["USDC"]
