import time
from unittest.mock import patch

from test.util.abstract_integration_test import AbstractPostgresTest


class TestPasswordReset(AbstractPostgresTest):
    BASE_PATH = "/api/v1/auths"

    def setup_method(self):
        super().setup_method()
        from open_webui.models.auths import Auths
        from open_webui.models.password_resets import PasswordReset
        from open_webui.models.users import Users
        from open_webui.routers import auths as auths_router
        from open_webui.utils.auth import get_password_hash

        auths_router._reset_attempts.clear()
        self.config = self.fast_api_client.app.state.config
        self._webui_url = self.config.WEBUI_URL
        self.config.WEBUI_URL = "https://chat.example.com"
        self.Auths = Auths
        self.Users = Users
        self.PasswordReset = PasswordReset
        self.user = Auths.insert_new_auth(
            email="jane@example.com",
            password=get_password_hash("old-pass"),
            name="Jane",
        )
        self.reset_links = []
        self.changed = []

    def teardown_method(self):
        from open_webui.internal.db import Session
        from sqlalchemy import text

        Session.execute(text("DELETE FROM password_reset"))
        Session.commit()
        self.config.WEBUI_URL = self._webui_url
        super().teardown_method()

    def _smtp(self, configured=True):
        def reset_email(config, to, token):
            self.reset_links.append((to, token))
            return True, ""

        def changed_email(config, to):
            self.changed.append(to)
            return True, ""

        return patch.multiple(
            "open_webui.routers.auths",
            smtp_is_configured=lambda config: "" if configured else "missing",
            deliver_password_reset_email=reset_email,
            deliver_password_changed_email=changed_email,
        )

    def _forgot(self, email="jane@example.com"):
        return self.fast_api_client.post(
            self.create_url("/password/forgot"), json={"email": email}
        )

    def _reset(self, token, password="new-pass"):
        return self.fast_api_client.post(
            self.create_url("/password/reset"),
            json={"token": token, "password": password},
        )

    def _row(self):
        from open_webui.internal.db import get_db

        with get_db() as db:
            return db.get(self.PasswordReset, self.user.id)

    def _age_row(self, **fields):
        from open_webui.internal.db import get_db

        with get_db() as db:
            db.query(self.PasswordReset).filter_by(user_id=self.user.id).update(fields)
            db.commit()

    def test_unknown_email_gets_the_same_reply_and_no_email(self):
        with self._smtp():
            known = self._forgot()
            unknown = self._forgot("nobody@example.com")
        assert known.status_code == unknown.status_code == 200
        assert known.json() == unknown.json() is True
        assert [to for to, _ in self.reset_links] == ["jane@example.com"]

    def test_only_the_token_hash_is_stored(self):
        from open_webui.utils.tokens import hash_token

        with self._smtp():
            self._forgot("  Jane@Example.com ")
        ((_, token),) = self.reset_links
        row = self._row()
        assert row.token_hash == hash_token(token)
        assert token not in (row.token_hash, row.user_id)
        assert row.expires_at - row.created_at == 60 * 60

    def test_reset_changes_password_signs_out_and_notifies(self):
        with self._smtp():
            self._forgot()
            token = self.reset_links[0][1]
            response = self._reset(token)
            assert response.status_code == 200
            assert self._reset(token).status_code == 400

        assert self.Auths.authenticate_user("jane@example.com", "new-pass")
        assert not self.Auths.authenticate_user("jane@example.com", "old-pass")
        assert self.Users.get_user_by_id(self.user.id).tokens_valid_after
        assert self.changed == ["jane@example.com"]

    def test_expired_link_is_refused(self):
        with self._smtp():
            self._forgot()
            self._age_row(expires_at=int(time.time()) - 1)
            response = self._reset(self.reset_links[0][1])
        assert response.status_code == 400
        assert self.Auths.authenticate_user("jane@example.com", "old-pass")

    def test_new_link_replaces_the_old_one(self):
        with self._smtp():
            self._forgot()
            self._age_row(created_at=int(time.time()) - 120)
            self._forgot()
            (_, old), (_, new) = self.reset_links
            assert self._reset(old).status_code == 400
            assert self._reset(new).status_code == 200

    def test_cooldown_sends_one_email(self):
        with self._smtp():
            self._forgot()
            self._forgot()
        assert len(self.reset_links) == 1

    def test_too_long_password_keeps_the_link(self):
        with self._smtp():
            self._forgot()
            token = self.reset_links[0][1]
            assert self._reset(token, "x" * 73).status_code == 400
            assert self._reset(token).status_code == 200

    def test_off_without_mail_settings(self):
        with self._smtp(configured=False):
            assert self._forgot().status_code == 400
            assert self._reset("anything").status_code == 400
            config = self.fast_api_client.get("/api/app_config").json()
        assert config["features"]["enable_password_reset"] is False
        assert self.reset_links == []

    def test_off_without_public_address(self):
        self.config.WEBUI_URL = "http://localhost:3000"
        with self._smtp():
            assert self._forgot().status_code == 400
            config = self.fast_api_client.get("/api/app_config").json()
        assert config["features"]["enable_password_reset"] is False

    def test_parallel_requests_issue_one_link(self):
        from concurrent.futures import ThreadPoolExecutor

        from open_webui.models.password_resets import PasswordResets

        PasswordResets.issue(self.user.id)
        self._age_row(created_at=int(time.time()) - 120)
        with ThreadPoolExecutor(8) as pool:
            issued = list(
                pool.map(lambda _: PasswordResets.issue(self.user.id), range(8))
            )
        assert sum(1 for i in issued if i) == 1

    def test_password_or_email_change_revokes_the_link(self):
        from open_webui.models.password_resets import PasswordResets

        with self._smtp():
            self._forgot()
            self.Auths.update_email_by_id(self.user.id, "jane@example.com")
            assert self._row()  # same address: link kept
            self.Auths.update_email_by_id(self.user.id, "jane@new.example.com")
            assert self._row() is None

            token, _ = PasswordResets.issue(self.user.id)
            self.Auths.update_user_password_by_id(self.user.id, "hash")
            assert self._reset(token).status_code == 400

    def test_requests_per_address_are_limited(self):
        with self._smtp():
            codes = [self._forgot().status_code for _ in range(11)]
        assert codes[:10] == [200] * 10
        assert codes[10] == 429
