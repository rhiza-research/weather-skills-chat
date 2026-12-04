"""A question to the browser fails at once when no browser holds the chat's session."""

import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from open_webui.socket import main as socket_main


class EventCallTest(unittest.TestCase):
    def _ask(self, session_pool):
        sio = AsyncMock()
        sio.call.return_value = True
        with patch.object(socket_main, "SESSION_POOL", session_pool), patch.object(socket_main, "sio", sio):
            call = socket_main.get_event_call({"chat_id": "c", "message_id": "m", "session_id": "sid-1"})
            try:
                return asyncio.run(call({"type": "confirmation"})), sio.call
            except ConnectionError as e:
                return e, sio.call

    def test_a_connected_browser_is_asked(self):
        answer, call = self._ask({"sid-1": {"id": "u"}})
        self.assertIs(answer, True)
        call.assert_awaited_once()

    def test_without_a_browser_it_fails_without_waiting(self):
        answer, call = self._ask({})
        self.assertIsInstance(answer, ConnectionError)
        call.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
