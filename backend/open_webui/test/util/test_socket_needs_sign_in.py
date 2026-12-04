"""The app socket accepts only connections that carry a valid sign-in token."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from open_webui.socket import main as socket_main


def _connect(auth, user=None):
    with (
        patch.object(socket_main, "get_user_from_token", return_value=user),
        patch.object(socket_main.sio, "emit", AsyncMock()),
        patch.dict(socket_main.SESSION_POOL, {}, clear=True),
        patch.dict(socket_main.USER_POOL, {}, clear=True),
    ):
        return asyncio.run(socket_main.connect("sid-1", {}, auth))


def test_connection_without_a_valid_token_is_refused():
    assert _connect(None) is False
    assert _connect({}) is False
    assert _connect({"token": "bad"}, user=None) is False


def test_signed_in_connection_is_accepted():
    user = SimpleNamespace(id="u1", model_dump=lambda: {"id": "u1"})
    assert _connect({"token": "t"}, user=user) is True
