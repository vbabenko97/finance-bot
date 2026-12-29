from unittest.mock import MagicMock, patch

import pytest

from tools.tracker import server


def test_mfa_session_is_used_before_server_starts():
    iam = MagicMock()
    iam.list_mfa_devices.return_value = {"MFADevices": [{"SerialNumber": "device"}]}
    sts = MagicMock()
    sts.get_session_token.return_value = {
        "Credentials": {
            "AccessKeyId": "temporary-key",
            "SecretAccessKey": "temporary-secret",
            "SessionToken": "temporary-token",
            "Expiration": "later",
        }
    }
    with (
        patch.object(server.boto3, "client", side_effect=[iam, sts]),
        patch.object(server.boto3, "setup_default_session") as setup,
        patch.object(server.getpass, "getpass", return_value="123456"),
        patch.object(server, "ThreadingHTTPServer") as http,
    ):
        assert server.main(["--user-id", "1", "--mfa"]) == 0

    sts.get_session_token.assert_called_once_with(SerialNumber="device", TokenCode="123456")
    setup.assert_called_once_with(
        aws_access_key_id="temporary-key",
        aws_secret_access_key="temporary-secret",
        aws_session_token="temporary-token",
    )
    http.return_value.serve_forever.assert_called_once()


def test_mfa_requires_one_device():
    with (
        patch.object(server.boto3, "client") as client,
        patch.object(server, "ThreadingHTTPServer") as http,
    ):
        client.return_value.list_mfa_devices.return_value = {"MFADevices": []}
        with pytest.raises(SystemExit, match="exactly one MFA device"):
            server.main(["--user-id", "1", "--mfa"])
    http.assert_not_called()


def test_browser_opens_after_mfa_and_server_bind():
    events = []
    iam = MagicMock()
    iam.list_mfa_devices.return_value = {"MFADevices": [{"SerialNumber": "device"}]}
    sts = MagicMock()
    sts.get_session_token.return_value = {
        "Credentials": {
            "AccessKeyId": "key",
            "SecretAccessKey": "secret",
            "SessionToken": "token",
            "Expiration": "later",
        }
    }
    sts.get_session_token.side_effect = lambda **kwargs: (events.append("mfa"), sts.get_session_token.return_value)[1]
    http = MagicMock()
    with (
        patch.object(server.boto3, "client", side_effect=[iam, sts]),
        patch.object(server.boto3, "setup_default_session"),
        patch.object(server.getpass, "getpass", return_value="123456"),
        patch.object(server, "ThreadingHTTPServer", side_effect=lambda *a: (events.append("bind"), http)[1]),
        patch.object(server.webbrowser, "open", side_effect=lambda url: events.append(url) or True),
    ):
        assert server.main(["--user-id", "1", "--mfa", "--open-browser", "--port", "8792"]) == 0
    assert events == ["mfa", "bind", "http://127.0.0.1:8792/"]
