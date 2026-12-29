import logging
from unittest.mock import patch

from tools.tracker import server


def test_failed_fx_refresh_returns_none_and_logs_the_failure(caplog):
    with (
        patch.object(server.dynamodb, "get_fx_rates_raw", return_value=None),
        patch("telegram_bot.bot.commands._fetch_fx_rates", return_value={"EUR": 0.92}),
        patch.object(server.dynamodb, "cache_fx_rates", side_effect=RuntimeError("expired credentials")),
        caplog.at_level(logging.ERROR, logger=server.__name__),
    ):
        assert server._load_fx_raw() is None

    assert "Failed to refresh FX rates" in caplog.text
    assert "expired credentials" in caplog.text
