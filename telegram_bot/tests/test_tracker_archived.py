from unittest.mock import patch

import pytest

from tools.tracker import server


def test_archived_account_metadata_remains_available_for_history():
    accounts = server._accounts_payload()
    assert accounts["closed_uah"]["archived"] is True
    assert accounts["closed_usd"]["display_name"] == "Closed USD"
    assert accounts["bank_uah_2"]["archived"] is False


@pytest.mark.parametrize("account", ["closed_uah", "closed_usd"])
@pytest.mark.parametrize("key", ["account", "from_account", "to_account", "source_account"])
def test_archived_accounts_rejected_at_tracker_input_boundary(account, key):
    with pytest.raises(server.EntryError, match="archived"):
        server._parse_account({key: account}, key)


def test_queued_archived_expense_does_not_write():
    entry = {
        "kind": "tx",
        "update_id": server.MIN_UPDATE_ID + 1,
        "date": "2026-10-11",
        "account": "closed_uah",
        "amount": "10",
        "direction": "out",
        "category": "groceries",
        "description": "Old queued expense",
    }
    with patch.object(server.dynamodb, "add_transaction") as write:
        result, _ = server._sync_entry(1, entry)
    assert result["status"] == "error"
    assert "archived" in result["detail"]
    write.assert_not_called()
