"""Text the server shows people is a locale key, so the chat shows it in the user's language.

The chat translates an error toast, a reply's error and a status line when the
server's English text is a key in the locale files (serverText in src/lib/i18n).
A message built with a value is a Localized: its template is the key.
"""

import ast
import asyncio
import json
import unittest
from pathlib import Path
from types import SimpleNamespace

from fastapi import HTTPException

from open_webui.constants import ERROR_MESSAGES, Localized
from open_webui.models.chats import (
    CHAT_BUSY_MESSAGE,
    CHAT_CONFLICT_MESSAGE,
    CHAT_SAVE_FAILED_MESSAGE,
)
from open_webui.models.usage import ORG_LIMIT_MESSAGE, USER_LIMIT_MESSAGE
from open_webui.routers.artifacts import artifact_link_exception_handler
from open_webui.routers.openai import provider_error_detail
from open_webui.routers.usage import CREDIT_REQUEST_FAILED
from open_webui.routers.users import FEEDBACK_FAILED
from open_webui.utils import skill_k8s_sandbox as k8s
from open_webui.utils.chat_realtime import REPLY_SAVE_FAILED_MESSAGE
from open_webui.utils.middleware import reply_error

OPEN_WEBUI = Path(__file__).resolve().parents[2]
LOCALES = OPEN_WEBUI.parents[1] / "src/lib/i18n/locales"
# Never shown to a person: a startup failure and an internal marker.
NOT_SHOWN = {"ENV_VAR_NOT_FOUND", "FILE_NOT_SENT"}


def _locale(name: str) -> dict:
    return json.loads((LOCALES / name / "translation.json").read_text())


def _server_literals() -> set[str]:
    """Literal HTTPException details, literal status lines (dicts with "done"),
    and Localized templates."""
    found = set()
    for path in OPEN_WEBUI.rglob("*.py"):
        if "test" in path.relative_to(OPEN_WEBUI).parts:
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            if (
                isinstance(node, ast.Call)
                and getattr(node.func, "id", getattr(node.func, "attr", None))
                == "HTTPException"
            ):
                values = [k.value for k in node.keywords if k.arg == "detail"]
            elif (
                isinstance(node, ast.Call)
                and getattr(node.func, "id", None) == "Localized"
            ):
                values = node.args[:1]
            elif isinstance(node, ast.Dict):
                keys = {k.value for k in node.keys if isinstance(k, ast.Constant)}
                values = (
                    [
                        v
                        for k, v in zip(node.keys, node.values)
                        if getattr(k, "value", None) == "description"
                    ]
                    if "done" in keys
                    else []
                )
            else:
                continue
            for value in values:
                if isinstance(value, ast.Constant) and isinstance(value.value, str):
                    found.add(value.value)
                elif isinstance(value, ast.IfExp):  # detail=detail if detail else "..."
                    if isinstance(value.orelse, ast.Constant) and isinstance(
                        value.orelse.value, str
                    ):
                        found.add(value.orelse.value)
    return found


def _shown_texts() -> set[str]:
    texts = _server_literals()
    texts |= {
        m.value
        for m in ERROR_MESSAGES
        if isinstance(m.value, str) and m.name not in NOT_SHOWN
    }
    texts |= {
        ERROR_MESSAGES.DEFAULT(),
        CHAT_BUSY_MESSAGE,
        CHAT_CONFLICT_MESSAGE,
        CHAT_SAVE_FAILED_MESSAGE,
        ORG_LIMIT_MESSAGE,
        USER_LIMIT_MESSAGE,
        CREDIT_REQUEST_FAILED,
        FEEDBACK_FAILED,
        REPLY_SAVE_FAILED_MESSAGE,
        k8s._waiting_status(None),
    }
    for warm in (True, False):
        texts.add(k8s._waiting_status(type("Runner", (), {"warm": warm})()))
    # Its templates are put together from parts, so ask it for each one.
    for status in (None, 500, 403):
        for provider in ("Acme", ""):
            texts.add(provider_error_detail(status, None, provider).localized["key"])
    return texts


class ServerTextLocaleTest(unittest.TestCase):
    def test_every_shown_text_is_a_locale_key(self):
        en = _locale("en-US")
        missing = sorted(t for t in _shown_texts() if t not in en)
        self.assertEqual(missing, [], "add these to every locale's translation.json")

    def test_french_and_spanish_translate_them(self):
        texts = _shown_texts()
        for name in ("fr-FR", "es-ES"):
            locale = _locale(name)
            untranslated = sorted(t for t in texts if not locale.get(t))
            self.assertEqual(untranslated, [], name)


class LocalizedTest(unittest.TestCase):
    def test_is_the_english_text_with_its_template(self):
        text = Localized("Artifact not found: {{path}}", path="out/map.png")
        self.assertEqual(text, "Artifact not found: out/map.png")
        self.assertEqual(
            text.localized,
            {"key": "Artifact not found: {{path}}", "values": {"path": "out/map.png"}},
        )

    def test_provider_error_names_the_provider_in_its_values(self):
        text = provider_error_detail(503, None, "Acme")
        self.assertEqual(
            text,
            "The model provider (Acme) had a temporary error. Try again in a moment.",
        )
        self.assertEqual(text.localized["values"]["provider"], "Acme")

    def test_a_reply_error_carries_the_template(self):
        text = Localized("Model '{{name}}' was not found", name="m")
        self.assertEqual(
            reply_error(text), {"content": text, "localized": text.localized}
        )
        self.assertEqual(reply_error("boom"), {"content": "boom"})

    def test_an_http_error_sends_the_template(self):
        request = SimpleNamespace(headers={}, url=SimpleNamespace(path="/api/v1/x"))
        text = Localized("Required field {{field}} is empty", field="host")
        response = asyncio.run(
            artifact_link_exception_handler(request, HTTPException(400, detail=text))
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            json.loads(response.body),
            {"detail": "Required field host is empty", "localized": text.localized},
        )
        plain = asyncio.run(
            artifact_link_exception_handler(
                request, HTTPException(404, detail="Not found")
            )
        )
        self.assertEqual(json.loads(plain.body), {"detail": "Not found"})


if __name__ == "__main__":
    unittest.main()
