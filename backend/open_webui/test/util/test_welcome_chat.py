"""The welcome tour's example chat: the fixture, and one live copy per user and organization."""

import html
import importlib.util
import json
import re
import tempfile
import unittest
import uuid
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi import FastAPI

import open_webui.config  # noqa: F401  Runs the migrations.
from open_webui.models.chats import Chats
from open_webui.models.users import Users
from open_webui.routers import chats as chats_router
from open_webui.utils.artifacts import provenance_for_png
from open_webui.utils.auth import get_verified_user
from open_webui.utils.organizations import get_active_organization_id
from open_webui.utils.model_messages import expand_ui_tool_history_messages
from open_webui.utils.welcome_chat import (
    SETTINGS_KEY,
    WELCOME_DIR,
    ensure_welcome_chat,
    welcome_document,
)

MAP = "ghana_rainfall/ghana_rfe2_rainfall_2026-11-23_29.png"
SKILL_CALLS = [
    "resolve_time",
    "rfe_fetch",
    "resolve_region",
    "rfe_fetch",
    "clip_region",
    "aggregate_temporal",
    "convert_to_totals",
    "inspect_zarr",
    "create_folder",
    "plot",
    "display_image",
    "point_value",
    "inspect_zarr",
]
REBUILD = "The chat format changed: update scripts/build_welcome_chat.py and run it again."


class WelcomeFixtureTest(unittest.TestCase):
    def setUp(self):
        self.doc = json.loads((WELCOME_DIR / "chat.json").read_text())
        self.messages = self.doc["history"]["messages"]

    def test_messages_form_one_thread_ending_at_the_current_message(self):
        for path in WELCOME_DIR.glob("chat*.json"):
            with self.subTest(path.name):
                doc = json.loads(path.read_text())
                messages = doc["history"]["messages"]
                roots = [m for m in messages.values() if m["parentId"] is None]
                self.assertEqual(len(roots), 1)
                current, walked = roots[0], 1
                while current["childrenIds"]:
                    (child,) = current["childrenIds"]
                    self.assertEqual(messages[child]["parentId"], current["id"])
                    current, walked = messages[child], walked + 1
                self.assertEqual(current["id"], doc["history"]["currentId"])
                self.assertEqual(walked, len(messages))

    def test_the_tour_has_skill_steps_a_shown_figure_and_its_files(self):
        content = "".join(m["content"] for m in self.messages.values())
        self.assertGreaterEqual(content.count('<details type="tool_calls" done="true"'), 3)
        shown = [
            json.loads(json.loads(html.unescape(args)))["path"]
            for args in re.findall(r'name="display_image" arguments="([^"]*)"', content)
        ]
        self.assertEqual(shown, [MAP])
        self.assertIn(MAP, zipfile.ZipFile(WELCOME_DIR / "artifacts.zip").namelist())

    def test_the_server_reads_back_every_skill_call(self):
        for path in sorted(WELCOME_DIR.glob("chat*.json")):
            with self.subTest(path.name):
                messages = json.loads(path.read_text())["history"]["messages"].values()
                thread = sorted(messages, key=lambda m: m["timestamp"])
                turns = expand_ui_tool_history_messages(
                    [{"role": m["role"], "content": m["content"]} for m in thread]
                )
                calls = [c["function"]["name"] for t in turns for c in t.get("tool_calls") or []]
                self.assertEqual(calls, SKILL_CALLS, REBUILD)
                results = [t["content"] for t in turns if t["role"] == "tool"]
                self.assertEqual(len(results), len(SKILL_CALLS), REBUILD)
                self.assertTrue(all(results), REBUILD)

    def test_each_reply_shows_as_one_response_with_or_without_a_model(self):
        for models in ([], ["model-a", "model-b"]):
            messages = welcome_document(models)["history"]["messages"].values()
            self.assertTrue(all(len(m["models"]) == 1 for m in messages if m["role"] == "user"))

    def test_the_fixture_stays_small(self):
        size = sum(p.stat().st_size for p in WELCOME_DIR.rglob("*") if p.is_file())
        self.assertLess(size, 1_000_000)


class EnsureWelcomeChatTest(unittest.TestCase):
    def setUp(self):
        self.user_id = f"user-{uuid.uuid4()}"
        Users.insert_new_user(self.user_id, "Tour", f"{self.user_id}@example.com", role="user")
        self.addCleanup(Users.delete_user_by_id, self.user_id)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.artifacts = Path(tmp.name)
        patcher = patch("open_webui.utils.artifacts.ARTIFACTS_DIR", self.artifacts)
        patcher.start()
        self.addCleanup(patcher.stop)

    def ensure(self, organization_id=None, language=""):
        chat = ensure_welcome_chat(
            self.user_id, organization_id or self.user_id, ["model-a"], language
        )
        self.addCleanup(Chats.delete_chat_by_id, chat.id)
        return chat

    def test_the_first_call_makes_a_copy_with_its_files_and_the_users_model(self):
        chat = self.ensure()

        self.assertEqual(chat.user_id, self.user_id)
        self.assertEqual(chat.chat["models"], ["model-a"])
        messages = chat.chat["history"]["messages"]
        self.assertEqual(len(messages), 6)
        self.assertFalse(any(key.startswith("welcome-") for key in messages))
        self.assertEqual(
            {m["model"] for m in messages.values() if m["role"] == "assistant"}, {"model-a"}
        )
        provenance = provenance_for_png(self.artifacts / chat.id / MAP)
        self.assertEqual(provenance["crumbs"][-1], "plot")
        self.assertIn("rfe-fetch", provenance["crumbs"])
        self.assertTrue(
            (self.artifacts / chat.id / "intermediate_results/rfe_ghana_weekly_mm.zarr").is_dir()
        )
        self.assertEqual(
            Users.get_user_by_id(self.user_id).settings.model_dump()[SETTINGS_KEY],
            {self.user_id: chat.id},
        )
        # The replies say "last week" about 23-29 November 2026, so the messages keep their times.
        fixture = json.loads((WELCOME_DIR / "chat.json").read_text())["history"]["messages"]
        self.assertEqual(
            sorted(m["timestamp"] for m in messages.values()),
            sorted(m["timestamp"] for m in fixture.values()),
        )

    def test_the_copy_is_in_the_interface_language_when_there_is_a_translation(self):
        self.assertEqual(self.ensure("fr", "fr-CA").title, "Conversation de bienvenue")
        self.assertEqual(self.ensure("es", "es-ES").title, "Chat de bienvenida")
        self.assertEqual(self.ensure("de", "de-DE").title, "Welcome chat")
        self.assertEqual(self.ensure("bad", "../chat").title, "Welcome chat")

    def test_a_second_call_returns_the_same_copy(self):
        first = self.ensure()
        self.assertEqual(self.ensure().id, first.id)

    def test_a_deleted_copy_is_made_again(self):
        first = self.ensure()
        Chats.delete_chat_by_id(first.id)

        again = self.ensure()

        self.assertNotEqual(again.id, first.id)
        self.assertIsNotNone(Chats.get_chat_by_id(again.id))
        self.assertTrue((self.artifacts / again.id / MAP).is_file())

    def test_each_organization_keeps_its_own_copy(self):
        personal = self.ensure()
        team_id = f"org-{uuid.uuid4()}"
        team = self.ensure(team_id)

        self.assertNotEqual(team.id, personal.id)
        self.assertEqual(team.organization_id, team_id)
        self.assertEqual(self.ensure().id, personal.id)
        self.assertEqual(self.ensure(team_id).id, team.id)

    def test_saving_the_ui_settings_keeps_the_recorded_copy(self):
        first = self.ensure()
        Users.update_user_settings_by_id(self.user_id, {"ui": {"tourSeen": True}})
        self.assertEqual(self.ensure().id, first.id)


class WelcomeRouteTest(unittest.IsolatedAsyncioTestCase):
    async def test_post_welcome_reaches_the_welcome_route_not_post_chat_by_id(self):
        user = SimpleNamespace(id="u1", role="user")
        app = FastAPI()
        app.include_router(chats_router.router, prefix="/api/v1/chats")
        app.dependency_overrides[get_verified_user] = lambda: user
        app.dependency_overrides[get_active_organization_id] = lambda: "org-1"
        made = SimpleNamespace(
            model_dump=lambda: {
                "id": "chat-w",
                "user_id": "u1",
                "title": "Welcome chat",
                "chat": {},
                "created_at": 1,
                "updated_at": 1,
                "archived": False,
                "pinned": False,
                "meta": {},
                "folder_id": None,
                "share_id": None,
            }
        )
        with patch("open_webui.utils.welcome_chat.ensure_welcome_chat", return_value=made) as ensure:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                response = await client.post(
                    "/api/v1/chats/welcome", json={"models": ["model-a"], "language": "fr-CA"}
                )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["id"], "chat-w")
        ensure.assert_called_once_with("u1", "org-1", ["model-a"], "fr-CA")


class TourSeenMigrationTest(unittest.TestCase):
    def test_existing_accounts_get_the_tour_and_keep_their_settings(self):
        engine = sa.create_engine("sqlite://")
        with engine.begin() as conn:
            conn.execute(sa.text('CREATE TABLE "user" (id TEXT PRIMARY KEY, settings TEXT)'))
            conn.execute(
                sa.text('INSERT INTO "user" VALUES (:id, :settings)'),
                [
                    {"id": "none", "settings": None},
                    {"id": "ui", "settings": json.dumps({"ui": {"models": ["a"]}, "other": 1})},
                ],
            )
            # The mark, then the migration that clears it.
            for name in ("tour_seen", "tour_unseen"):
                path = next(
                    Path(open_webui.config.__file__).parent.glob(f"migrations/versions/*_{name}.py")
                )
                spec = importlib.util.spec_from_file_location(name, path)
                migration = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(migration)
                with Operations.context(MigrationContext.configure(conn)):
                    migration.upgrade()
            rows = dict(conn.execute(sa.text('SELECT id, settings FROM "user"')).all())
        self.assertEqual(json.loads(rows["none"]), {"ui": {}})
        self.assertEqual(json.loads(rows["ui"]), {"ui": {"models": ["a"]}, "other": 1})


if __name__ == "__main__":
    unittest.main()
