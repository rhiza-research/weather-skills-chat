"""Env-set keys pin PersistentConfig; unset keys still load/save from the DB."""

from __future__ import annotations

import copy
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from open_webui import config
from open_webui.config import (
    PERSISTENT_CONFIG_REGISTRY,
    AppConfig,
    Config,
    PersistentConfig,
    persistent_config_env_is_set,
)
from open_webui.internal.db import get_db
from open_webui.utils.auth import get_admin_user


class PersistentConfigEnvIsSetTest(unittest.TestCase):
    def test_unset_is_not_set(self):
        os.environ.pop("WEATHER_SKILLS_TEST_UNSET", None)
        self.assertFalse(persistent_config_env_is_set("WEATHER_SKILLS_TEST_UNSET"))

    def test_empty_string_is_set(self):
        with patch.dict(os.environ, {"WEATHER_SKILLS_TEST_EMPTY": ""}):
            self.assertTrue(persistent_config_env_is_set("WEATHER_SKILLS_TEST_EMPTY"))

    def test_present_is_set(self):
        with patch.dict(os.environ, {"WEATHER_SKILLS_TEST_PRESENT": "false"}):
            self.assertTrue(persistent_config_env_is_set("WEATHER_SKILLS_TEST_PRESENT"))


class PersistentConfigPrecedenceTest(unittest.TestCase):
    def setUp(self):
        self._added: list[PersistentConfig] = []

    def tearDown(self):
        for item in self._added:
            try:
                PERSISTENT_CONFIG_REGISTRY.remove(item)
            except ValueError:
                pass

    def _make(
        self, env_name: str, env_value, db_value, **patch_env
    ) -> PersistentConfig:
        env = {k: str(v) for k, v in patch_env.items()}
        with patch.dict(os.environ, env, clear=False):
            if env_name not in env:
                os.environ.pop(env_name, None)
            with patch("open_webui.config.get_config_value", return_value=db_value):
                cfg = PersistentConfig(env_name, "test.flag", env_value)
        self._added.append(cfg)
        return cfg

    def test_env_wins_over_database(self):
        cfg = self._make(
            "WEATHER_SKILLS_TEST_PIN",
            True,
            False,
            WEATHER_SKILLS_TEST_PIN="true",
        )
        self.assertTrue(cfg.value)

    def test_database_used_when_env_unset(self):
        cfg = self._make("WEATHER_SKILLS_TEST_DB", True, False)
        self.assertFalse(cfg.value)

    def test_default_when_env_and_db_unset(self):
        cfg = self._make("WEATHER_SKILLS_TEST_DEFAULT", "default", None)
        self.assertEqual(cfg.value, "default")

    def test_update_does_not_clobber_env(self):
        cfg = self._make(
            "WEATHER_SKILLS_TEST_UPDATE",
            "from-env",
            "from-db",
            WEATHER_SKILLS_TEST_UPDATE="from-env",
        )
        with patch.dict(os.environ, {"WEATHER_SKILLS_TEST_UPDATE": "from-env"}):
            with patch(
                "open_webui.config.get_config_value", return_value="from-ui"
            ):
                cfg.update()
        self.assertEqual(cfg.value, "from-env")

    def test_update_applies_db_when_env_unset(self):
        cfg = self._make("WEATHER_SKILLS_TEST_UPDATE_DB", "from-env", "from-db")
        os.environ.pop("WEATHER_SKILLS_TEST_UPDATE_DB", None)
        with patch(
            "open_webui.config.get_config_value", return_value="from-ui"
        ):
            cfg.update()
        self.assertEqual(cfg.value, "from-ui")

    def test_appconfig_setattr_does_not_clobber_env(self):
        cfg = self._make(
            "WEATHER_SKILLS_TEST_UI",
            "from-env",
            "from-db",
            WEATHER_SKILLS_TEST_UI="from-env",
        )
        app = AppConfig()
        app.TEST_UI = cfg
        with patch.dict(os.environ, {"WEATHER_SKILLS_TEST_UI": "from-env"}):
            app.TEST_UI = "from-ui"
        self.assertEqual(app.TEST_UI, "from-env")
        self.assertEqual(cfg.value, "from-env")


class SeveralServersTest(unittest.TestCase):
    """Settings are stored once and each server keeps a copy."""

    def setUp(self):
        self.app = AppConfig()
        self._added: list[PersistentConfig] = []
        self.app.ONE = self._make("WEATHER_SKILLS_TEST_ONE", "several.one")
        self.app.TWO = self._make("WEATHER_SKILLS_TEST_TWO", "several.two")
        self.addCleanup(self._forget)

    def _make(self, env_name, path) -> PersistentConfig:
        os.environ.pop(env_name, None)
        cfg = PersistentConfig(env_name, path, "default")
        self._added.append(cfg)
        return cfg

    def _forget(self):
        for item in self._added:
            PERSISTENT_CONFIG_REGISTRY.remove(item)

    def _another_server_saves(self, path, value):
        """Change the stored settings without this server's copy hearing of it."""
        with get_db() as db:
            row = db.query(Config).order_by(Config.id.desc()).first()
            data = copy.deepcopy(row.data)
            section, leaf = path.split(".")
            data.setdefault(section, {})[leaf] = value
            row.data = data
            db.commit()

    def test_a_setting_saved_elsewhere_reaches_this_server(self):
        self.app.ONE = "mine"
        self._another_server_saves("several.one", "theirs")
        self.assertEqual(self.app.ONE, "mine")
        config.refresh_config()
        self.assertEqual(self.app.ONE, "theirs")
        self.assertEqual(self.app.TWO, "default")

    def test_an_admin_request_reads_what_was_saved_elsewhere_first(self):
        self.app.ONE = "mine"
        self._another_server_saves("several.one", "theirs")
        get_admin_user(user=SimpleNamespace(role="admin"))
        self.assertEqual(self.app.ONE, "theirs")

    def test_saving_keeps_what_another_server_saved(self):
        self.app.ONE = "mine"
        self._another_server_saves("several.one", "theirs")
        # This server's copy still says "mine" when it saves something else.
        self.app.TWO = "also mine"
        self.assertEqual(config.get_config()["several"], {"one": "theirs", "two": "also mine"})
        self.assertEqual(self.app.ONE, "theirs")

    def test_a_setting_pinned_by_the_environment_stays(self):
        self.app.ONE = "mine"
        self._another_server_saves("several.one", "theirs")
        with patch.dict(os.environ, {"WEATHER_SKILLS_TEST_ONE": "pinned"}):
            config.refresh_config()
        self.assertEqual(self.app.ONE, "mine")

    def test_a_refresh_with_nothing_new_changes_nothing(self):
        self.app.ONE = "mine"
        before = config.CONFIG_DATA
        config.refresh_config()
        self.assertIs(config.CONFIG_DATA, before)

    def test_the_log_names_the_setting_but_not_its_value(self):
        self.app.ONE = "mine"
        self._another_server_saves("several.one", "sk-secret")
        with self.assertLogs(config.log, level="INFO") as logs:
            config.refresh_config()
        self.assertIn("WEATHER_SKILLS_TEST_ONE", "\n".join(logs.output))
        self.assertNotIn("sk-secret", "\n".join(logs.output))
