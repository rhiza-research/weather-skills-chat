import importlib.util
import json
import time
import unittest
import uuid
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from test.util.abstract_integration_test import AbstractPostgresTest
from test.util.mock_user import mock_webui_user

DAY = 24 * 60 * 60


def _new_user(role="user"):
    from open_webui.models.auths import Auths

    return Auths.insert_new_auth(
        email=f"keys-{uuid.uuid4().hex[:8]}@example.com",
        password="password",
        name="Keys",
        profile_image_url="/user.png",
        role=role,
    )


class TestApiKeys(AbstractPostgresTest):
    BASE_PATH = "/api/v1/auths"

    def setup_method(self):
        # teardown_method deletes every user after each test.
        super().setup_method()
        from open_webui.models.chats import ChatForm, Chats

        self.user = _new_user()
        self.chat = Chats.insert_new_chat(self.user.id, ChatForm(chat={"title": "t"}))

    def _key(self, scopes, expires_at=None, user=None):
        from open_webui.models.api_keys import ApiKeys

        key = f"sk-{uuid.uuid4().hex}{uuid.uuid4().hex}"
        ApiKeys.put(
            str(uuid.uuid4()),
            (user or self.user).id,
            "test",
            key,
            scopes,
            expires_at or int(time.time()) + DAY,
        )
        return key

    def _call(self, key, method, path, platform=False, **kwargs):
        headers = {"Authorization": f"Bearer {key}"}
        if platform:
            # Admin routes need the platform organization, as staging.py sends.
            headers["X-Organization-Id"] = "platform"
        return self.fast_api_client.request(method, path, headers=headers, **kwargs)

    def _platform_admin(self):
        from open_webui.models.organizations import PLATFORM_ORG_ID, Organizations

        admin = _new_user(role="admin")
        Organizations.ensure_platform()
        Organizations.add_member(PLATFORM_ORG_ID, admin.id, "admin")
        return admin

    def _create(self, user=None, **body):
        body = {"name": "CI", "scopes": ["chats:read"], "expires_in_days": 30, **body}
        with mock_webui_user(id=(user or self.user).id):
            return self.fast_api_client.post(self.create_url("/api_keys"), json=body)

    def test_the_key_is_shown_once_and_stored_only_as_a_salted_hash(self):
        from open_webui.internal.db import get_db
        from open_webui.models.api_keys import ApiKey

        response = self._create()
        assert response.status_code == 200, response.text
        created = response.json()
        key = created["key"]
        assert key.startswith("sk-") and len(key) > 40
        assert created["prefix"] == key[:11]
        assert created["scopes"] == ["chats:read"]
        assert abs(created["expires_at"] - (time.time() + 30 * DAY)) < 60

        with mock_webui_user(id=self.user.id):
            listed = self.fast_api_client.get(self.create_url("/api_keys")).json()
        mine = next(k for k in listed if k["id"] == created["id"])
        assert not {"key", "salt", "key_hash"} & set(mine)

        with get_db() as db:
            row = db.get(ApiKey, created["id"])
            assert key not in (row.key_hash, row.salt, row.prefix)
            assert len(row.salt) == 32
        assert self._call(key, "GET", "/api/v1/chats/").status_code == 200

    def test_the_same_key_hashes_differently_each_time(self):
        from open_webui.models.api_keys import hash_key

        assert hash_key("sk-same", "a" * 32) != hash_key("sk-same", "b" * 32)

    def test_creating_refuses_bad_names_scopes_and_lifetimes(self):
        assert self._create(name="  ").status_code == 400
        assert self._create(scopes=[]).status_code == 400
        assert self._create(scopes=["admin"]).status_code == 400
        assert self._create(expires_in_days=0).status_code == 422
        assert self._create(expires_in_days=366).status_code == 422
        assert self._create(expires_in_days=365).status_code == 200

    def test_there_is_no_full_access(self):
        assert self._create(scopes=["full"]).status_code == 400

    def test_a_user_deletes_only_their_own_keys(self):
        from open_webui.models.api_keys import ApiKeys

        other = _new_user()
        theirs, their_key = ApiKeys.create(other.id, "theirs", ["chats:read"], 30)
        mine = self._create().json()
        with mock_webui_user(id=self.user.id):
            assert (
                self.fast_api_client.delete(
                    self.create_url(f"/api_keys/{theirs.id}")
                ).status_code
                == 404
            )
            assert (
                self.fast_api_client.delete(
                    self.create_url(f"/api_keys/{mine['id']}")
                ).status_code
                == 200
            )
        assert ApiKeys.get_by_key(their_key) is not None
        assert ApiKeys.get_by_key(mine["key"]) is None

    def test_a_key_cannot_manage_keys(self):
        from open_webui.models.api_keys import ALL_ADMIN_SCOPES

        # self.user, the first account, is the platform owner.
        key = self._key(ALL_ADMIN_SCOPES)
        assert self._call(key, "GET", "/api/v1/auths/api_keys").status_code == 403
        assert (
            self._call(
                key,
                "POST",
                "/api/v1/auths/api_keys",
                json={"name": "n", "scopes": ["chats:read"], "expires_in_days": 365},
            ).status_code
            == 403
        )

    def test_a_key_cannot_get_a_sign_in(self):
        from open_webui.models.api_keys import ALL_ADMIN_SCOPES

        key = self._key(ALL_ADMIN_SCOPES)
        response = self._call(key, "GET", "/api/v1/auths/")
        assert response.status_code == 403
        assert "token" not in response.json()
        assert "set-cookie" not in response.headers

    def test_expired_and_unknown_keys_are_refused(self):
        expired = self._key(["chats:read"], expires_at=int(time.time()) - 1)
        assert self._call(expired, "GET", "/api/v1/chats/").status_code == 401
        assert self._call("sk-unknown-key", "GET", "/api/v1/chats/").status_code == 401

    def test_signing_out_everywhere_keeps_keys(self):
        from open_webui.models.users import Users

        key = self._key(["chats:read"])
        Users.update_user_by_id(
            self.user.id, {"tokens_valid_after": int(time.time()) + 60}
        )
        try:
            assert self._call(key, "GET", "/api/v1/chats/").status_code == 200
        finally:
            Users.update_user_by_id(self.user.id, {"tokens_valid_after": None})

    def test_deleting_a_user_deletes_their_keys(self):
        from open_webui.models.api_keys import ApiKeys
        from open_webui.models.users import Users

        other = _new_user()
        _, key = ApiKeys.create(other.id, "k", ["chats:read"], 30)
        Users.delete_user_by_id(other.id)
        assert ApiKeys.get_by_key(key) is None

    def test_scopes(self):
        chat = self.chat.id
        list_chats = ("GET", "/api/v1/chats/", {})
        new_chat = ("POST", "/api/v1/chats/new", {"json": {"chat": {"title": "k"}}})
        read_artifacts = ("GET", f"/api/v1/chats/{chat}/artifacts/copy", {})
        # 422 is past the scope check: the upload has no file.
        write_artifacts = ("POST", f"/api/v1/chats/{chat}/artifacts", {})
        # No scope covers this.
        other_route = ("GET", "/api/v1/folders/", {})
        expected = {
            ("chats:read",): (200, 403, 200, 403, 403),
            ("artifacts:read",): (403, 403, 200, 403, 403),
            ("chats:write",): (403, 200, 403, 422, 403),
            ("artifacts:write",): (403, 403, 403, 422, 403),
            ("chats:read", "artifacts:write"): (200, 403, 200, 422, 403),
        }
        for scopes, statuses in expected.items():
            key = self._key(list(scopes))
            got = tuple(
                self._call(key, method, path, **kwargs).status_code
                for method, path, kwargs in (
                    list_chats,
                    new_chat,
                    read_artifacts,
                    write_artifacts,
                    other_route,
                )
            )
            assert got == statuses, (scopes, got)

    def test_only_admins_can_give_a_key_admin_scopes(self):
        # self.user, the first account, is the platform owner.
        regular = _new_user()
        admin = self._platform_admin()
        for scope in ("users:read", "users:write", "admin:read", "admin:write"):
            assert self._create(user=regular, scopes=[scope]).status_code == 403
            assert self._create(user=admin, scopes=[scope]).status_code == 200

    def test_admin_scopes(self):
        from open_webui.constants import ERROR_MESSAGES

        admin = self._platform_admin()
        routes = {
            "users": ("GET", "/api/v1/users/", {}),
            "groups": ("GET", "/api/v1/groups/", {}),
            "users write": ("POST", "/api/v1/groups/create", {"json": {}}),
            "config": ("GET", "/api/v1/auths/admin/config", {}),
            "export": ("GET", "/api/v1/configs/export", {}),
            "models": ("GET", "/api/v1/models/", {}),
            "skills": ("GET", "/api/v1/skills/", {}),
            "config write": ("POST", "/api/v1/tasks/config/update", {"json": {}}),
            "chats": ("GET", "/api/v1/chats/", {}),
            "chat tags": ("GET", "/api/v1/chats/tags?name=x", {}),
            "folders": ("GET", "/api/v1/folders/", {}),
        }
        allowed = {
            ("users:read",): {"users", "groups"},
            ("users:write",): {"users write"},
            ("admin:read",): {"config", "export", "models", "skills"},
            ("admin:write",): {"config write"},
            ("admin:read", "chats:read"): {
                "config",
                "export",
                "models",
                "skills",
                "chats",
                "chat tags",
            },
        }
        for scopes, expected in allowed.items():
            key = self._key(list(scopes), user=admin)
            got = set()
            for name, (method, path, kwargs) in routes.items():
                response = self._call(key, method, path, platform=True, **kwargs)
                assert response.status_code != 401, (scopes, name, response.text)
                body = response.json()
                denied = (
                    isinstance(body, dict)
                    and body.get("detail") == ERROR_MESSAGES.API_KEY_SCOPE_NOT_ALLOWED
                )
                if not denied:
                    got.add(name)
            assert got == expected, (scopes, got)

    def test_admin_scopes_stop_working_when_the_owner_is_not_an_admin(self):
        # A route any signed-in user may call, so only the scope can refuse it.
        key = self._key(["users:read"], user=_new_user())
        assert self._call(key, "GET", "/api/v1/users/user/settings").status_code == 403
        admin = self._platform_admin()
        key = self._key(["users:read"], user=admin)
        assert self._call(key, "GET", "/api/v1/users/user/settings").status_code == 200

    def test_a_key_never_sees_the_ldap_bind_password(self):
        import copy

        from open_webui.config import get_config, save_config

        saved = get_config()
        config = copy.deepcopy(saved)
        config.setdefault("ldap", {}).setdefault("server", {})["app_password"] = "pw"
        save_config(config)
        try:
            # self.user, the first account, is the platform owner.
            key = self._key(["admin:read"])
            exported = self._call(key, "GET", "/api/v1/configs/export", platform=True)
            assert exported.status_code == 200, exported.text
            assert "app_password" not in exported.json()["ldap"]["server"]
            server = self._call(
                key, "GET", "/api/v1/auths/admin/config/ldap/server", platform=True
            )
            assert server.status_code == 403
            # A signed-in admin's export keeps it, so it imports back whole.
            with mock_webui_user(id=self.user.id, role="admin"):
                full = self.fast_api_client.get("/api/v1/configs/export").json()
            assert full["ldap"]["server"]["app_password"] == "pw"
            assert get_config()["ldap"]["server"]["app_password"] == "pw"
        finally:
            save_config(saved)

    def test_admin_settings_paths_are_real_routes(self):
        from open_webui.main import app
        from open_webui.models.api_keys import ADMIN_SETTINGS_PATHS

        paths = {getattr(route, "path", None) for route in app.routes}
        assert ADMIN_SETTINGS_PATHS <= paths, ADMIN_SETTINGS_PATHS - paths

    def test_chats_by_tag_is_a_read_and_the_old_post_still_works(self):
        from open_webui.models.chats import Chats

        Chats.add_chat_tag_by_id_and_user_id_and_tag_name(
            self.chat.id, self.user.id, "seed"
        )
        key = self._key(["chats:read"])
        got = self._call(key, "GET", "/api/v1/chats/tags?name=seed")
        assert [c["id"] for c in got.json()] == [self.chat.id]
        # The POST alias counts as a write.
        post = ("POST", "/api/v1/chats/tags")
        assert self._call(key, *post, json={"name": "seed"}).status_code == 403
        writer = self._call(self._key(["chats:write"]), *post, json={"name": "seed"})
        assert [c["id"] for c in writer.json()] == [self.chat.id]

    def test_no_key_can_change_who_can_sign_in(self):
        from open_webui.constants import ERROR_MESSAGES
        from open_webui.models.api_keys import ALL_ADMIN_SCOPES

        # self.user, the first account, is the platform owner.
        key = self._key(ALL_ADMIN_SCOPES)
        other = _new_user()
        profile = {"name": "N", "email": other.email, "profile_image_url": "/u.png"}
        refused = {
            "set a password": (
                "POST",
                f"/api/v1/users/{other.id}/update",
                {**profile, "password": "a-new-password-1"},
            ),
            "change an email": (
                "POST",
                f"/api/v1/users/{other.id}/update",
                {**profile, "email": "taken-over@example.com"},
            ),
            "change a role": (
                "POST",
                "/api/v1/users/update/role",
                {"id": other.id, "role": "user"},
            ),
            "add a platform member": (
                "POST",
                "/api/v1/organizations/platform/members",
                {"user_id": other.id, "role": "admin"},
            ),
            "change a platform role": (
                "POST",
                f"/api/v1/organizations/platform/members/{self.user.id}",
                {"role": "admin"},
            ),
            "invite an admin": (
                "POST",
                "/api/v1/users/invitations",
                {"email": "new-admin@example.com", "role": "admin"},
            ),
            "invite to the platform": (
                "POST",
                "/api/v1/organizations/platform/invitations",
                {"email": "new-admin@example.com"},
            ),
            "auth settings": ("POST", "/api/v1/auths/admin/config", {}),
            "LDAP": ("POST", "/api/v1/auths/admin/config/ldap", {}),
            "LDAP server": ("POST", "/api/v1/auths/admin/config/ldap/server", {}),
            "import settings": ("POST", "/api/v1/configs/import", {"config": {}}),
            "mail server": (
                "POST",
                "/api/v1/configs/email_tool",
                {"EMAIL_TOOL_SMTP_HOST": "smtp.elsewhere.example"},
            ),
            "tool servers": (
                "POST",
                "/api/v1/configs/tool_servers",
                {"TOOL_SERVER_CONNECTIONS": []},
            ),
        }
        refusals = {
            ERROR_MESSAGES.API_KEY_NOT_ALLOWED_HERE,
            ERROR_MESSAGES.API_KEY_SCOPE_NOT_ALLOWED,
        }
        for name, (method, path, body) in refused.items():
            response = self._call(key, method, path, platform=True, json=body)
            assert response.status_code == 403, (name, response.text)
            assert response.json()["detail"] in refusals, (name, response.text)

        # The same key still changes a name, and reads the sign-in settings.
        renamed = self._call(
            key, "POST", f"/api/v1/users/{other.id}/update", platform=True, json=profile
        )
        assert renamed.status_code == 200, renamed.text
        config = self._call(key, "GET", "/api/v1/auths/admin/config", platform=True)
        assert config.status_code == 200, config.text


class ApiKeysMigrationTest(unittest.TestCase):
    def test_plain_text_keys_become_hashed_keys_with_every_scope_they_can_hold(self):
        self._migrate("api_key VARCHAR UNIQUE")

    def test_an_indexed_key_column_from_old_installs_is_dropped(self):
        self._migrate(
            "api_key VARCHAR",
            'CREATE UNIQUE INDEX "user_api_key" ON "user" ("api_key")',
        )

    def _migrate(self, key_column, extra_sql=None):
        import open_webui.config
        from open_webui.models.api_keys import ALL_ADMIN_SCOPES, hash_key

        path = next(
            Path(open_webui.config.__file__).parent.glob(
                "migrations/versions/*_api_keys.py"
            )
        )
        spec = importlib.util.spec_from_file_location("api_keys_migration", path)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        keys = {
            "user": "sk-0123456789abcdef0123456789abcdef",
            "admin": "sk-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            "member": "sk-bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
        }
        engine = sa.create_engine("sqlite://")
        with engine.begin() as conn:
            conn.execute(
                sa.text(
                    'CREATE TABLE "user" '
                    f"(id TEXT PRIMARY KEY, name TEXT, role TEXT, {key_column})"
                )
            )
            conn.execute(
                sa.text(
                    "CREATE TABLE organization_member "
                    "(organization_id TEXT, user_id TEXT, role TEXT)"
                )
            )
            if extra_sql:
                conn.execute(sa.text(extra_sql))
            conn.execute(
                sa.text('INSERT INTO "user" VALUES (:id, :id, :role, :key)'),
                [
                    {"id": "user", "role": "user", "key": keys["user"]},
                    # A stored admin role, and a platform admin by membership.
                    {"id": "admin", "role": "admin", "key": keys["admin"]},
                    {"id": "member", "role": "user", "key": keys["member"]},
                    {"id": "keyless", "role": "user", "key": None},
                ],
            )
            conn.execute(
                sa.text(
                    "INSERT INTO organization_member VALUES ('platform', 'member', 'owner')"
                )
            )
            with Operations.context(MigrationContext.configure(conn)):
                migration.upgrade()
            columns = {c["name"] for c in sa.inspect(conn).get_columns("user")}
            rows = conn.execute(
                sa.text(
                    "SELECT user_id, prefix, salt, key_hash, scopes, expires_at "
                    "FROM api_key"
                )
            ).all()

        self.assertNotIn("api_key", columns)
        by_user = {row[0]: row for row in rows}
        self.assertEqual(set(by_user), {"user", "admin", "member"})
        expected = {
            "user": ["chats:read", "chats:write"],
            "admin": ALL_ADMIN_SCOPES,
            "member": ALL_ADMIN_SCOPES,
        }
        for user_id, (_, prefix, salt, key_hash, scopes, expires_at) in by_user.items():
            self.assertEqual(prefix, keys[user_id][:11])
            self.assertEqual(key_hash, hash_key(keys[user_id], salt))
            self.assertEqual(json.loads(scopes), expected[user_id])
            self.assertAlmostEqual(expires_at, time.time() + 365 * DAY, delta=60)
