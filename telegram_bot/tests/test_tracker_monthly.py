"""Exercise the data shared by the monthly chart and table without accessing the live tracker."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

_INDEX_HTML = Path(__file__).resolve().parents[2] / "tools" / "tracker" / "index.html"


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_monthly_series_keeps_gaps_and_net_refunds():
    html = _INDEX_HTML.read_text(encoding="utf-8")
    functions = re.findall(r"^function (?:flows|monthlySeries)\(.*?^\}", html, re.MULTILINE | re.DOTALL)
    assert len(functions) == 2
    script = """
        const YEAR = "2026";
        const toEur = (minor, currency) => currency === "EUR" ? minor / 100 : null;
        const DATA = {
          categories: { refund: {offsets_spending: true} }, buckets: { groceries: "needs" },
          transactions: [
            ["2026-03-01", "income", "refund", 1500],
            ["2025-12-31", "income", "salary", 99900],
            ["2026-01-03", "income", "salary", 90000],
            ["2026-01-05", "consumption", "groceries", -2500],
            ["2026-01-05", "movement", "transfer", -42500],
            ["2026-01-06", "income", "refund", 500],
            ["2026-01-07", "consumption", "groceries", -700, "USDC"],
          ].map(([date, mode, category, signed_amount_minor, currency = "EUR"]) =>
            ({date, mode, category, signed_amount_minor, currency})),
        };
    """
    script += "\n".join(functions)
    script += """
        const summary = () => monthlySeries().map(f => [f.month, f.index, f.income, f.spend, f.net]);
        const recorded = summary();
        DATA.transactions = [];
        console.log(JSON.stringify([recorded, summary()]));
    """
    result = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True, timeout=30)
    recorded, empty = json.loads(result.stdout)
    assert recorded == [["2026-01", 0, 900, 20, 880], ["2026-03", 2, 0, -15, 15]]
    assert empty == []
