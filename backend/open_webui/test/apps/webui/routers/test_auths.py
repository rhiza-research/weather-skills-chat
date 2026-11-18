from test.util.abstract_integration_test import AbstractPostgresTest
from test.util.mock_user import mock_webui_user


class TestAuths(AbstractPostgresTest):
    BASE_PATH = "/api/v1/auths"

    def setup_class(cls):
        super().setup_class()
        from open_webui.models.auths import Auths
        from open_webui.models.users import Users

        cls.users = Users
        cls.auths = Auths

    def test_get_session_user(self):
        with mock_webui_user():
            response = self.fast_api_client.get(self.create_url(""))
        assert response.status_code == 200
        data = response.json()
        assert set(data) == {
            "id",
            "name",
            "email",
            "role",
            "profile_image_url",
            "token",
            "token_type",
            "expires_at",
            "permissions",
        }
        assert data["id"] == "1"
        assert data["name"] == "John Doe"
        assert data["email"] == "john.doe@openwebui.com"
        assert data["role"] == "user"
        assert data["profile_image_url"] == "/user.png"
        assert data["token_type"] == "Bearer"
        assert isinstance(data["token"], str) and data["token"]
        assert isinstance(data["permissions"], dict)

    def test_session_refresh_keeps_expiry(self):
        import time

        import jwt
        from open_webui.utils.auth import ALGORITHM, SESSION_SECRET, decode_token

        exp = int(time.time()) + 600
        presented = jwt.encode(
            {"id": "1", "iat": int(time.time()), "exp": exp},
            SESSION_SECRET,
            algorithm=ALGORITHM,
        )
        with mock_webui_user():
            response = self.fast_api_client.get(
                self.create_url(""), headers={"Authorization": f"Bearer {presented}"}
            )
        assert response.status_code == 200
        assert response.json()["expires_at"] == exp
        assert decode_token(response.json()["token"])["exp"] == exp

    def test_update_profile(self):
        from open_webui.utils.auth import get_password_hash

        user = self.auths.insert_new_auth(
            email="john.doe@openwebui.com",
            password=get_password_hash("old_password"),
            name="John Doe",
            profile_image_url="/user.png",
            role="user",
        )

        with mock_webui_user(id=user.id):
            response = self.fast_api_client.post(
                self.create_url("/update/profile"),
                json={"name": "John Doe 2", "profile_image_url": "/user2.png"},
            )
        assert response.status_code == 200
        db_user = self.users.get_user_by_id(user.id)
        assert db_user.name == "John Doe 2"
        assert db_user.profile_image_url == "/user2.png"

    def test_update_password(self):
        from open_webui.utils.auth import get_password_hash

        user = self.auths.insert_new_auth(
            email="john.doe@openwebui.com",
            password=get_password_hash("old_password"),
            name="John Doe",
            profile_image_url="/user.png",
            role="user",
        )

        with mock_webui_user(id=user.id):
            response = self.fast_api_client.post(
                self.create_url("/update/password"),
                json={"password": "old_password", "new_password": "new_password"},
            )
        assert response.status_code == 200
        # Other sessions end; the response carries this browser's new token.
        assert response.json()["token"]
        assert self.users.get_user_by_id(user.id).tokens_valid_after

        old_auth = self.auths.authenticate_user(
            "john.doe@openwebui.com", "old_password"
        )
        assert old_auth is None
        new_auth = self.auths.authenticate_user(
            "john.doe@openwebui.com", "new_password"
        )
        assert new_auth is not None

    def test_signout_all(self):
        import time

        import jwt
        from open_webui.utils.auth import ALGORITHM, SESSION_SECRET
        from open_webui.utils.auth import get_user_from_token

        user = self.users.insert_new_user(
            id="2", name="Jane", email="jane@openwebui.com", role="user"
        )
        old_token = jwt.encode(
            {
                "id": user.id,
                "iat": int(time.time()) - 60,
                "exp": int(time.time()) + 600,
            },
            SESSION_SECRET,
            algorithm=ALGORITHM,
        )
        assert get_user_from_token(old_token) is not None

        with mock_webui_user(id=user.id):
            response = self.fast_api_client.post(self.create_url("/signout/all"))
        assert response.status_code == 200
        assert self.users.get_user_by_id(user.id).tokens_valid_after
        assert get_user_from_token(old_token) is None
        assert get_user_from_token(response.json()["token"]) is not None

    def test_signin(self):
        from open_webui.utils.auth import get_password_hash

        user = self.auths.insert_new_auth(
            email="john.doe@openwebui.com",
            password=get_password_hash("password"),
            name="John Doe",
            profile_image_url="/user.png",
            role="user",
        )
        response = self.fast_api_client.post(
            self.create_url("/signin"),
            json={"email": "john.doe@openwebui.com", "password": "password"},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["id"] == user.id
        assert data["name"] == "John Doe"
        assert data["email"] == "john.doe@openwebui.com"
        assert data["role"] == "user"
        assert data["profile_image_url"] == "/user.png"
        assert data["token"] is not None and len(data["token"]) > 0
        assert data["token_type"] == "Bearer"

    def test_signup(self):
        response = self.fast_api_client.post(
            self.create_url("/signup"),
            json={
                "name": "John Doe",
                "email": "john.doe@openwebui.com",
                "password": "a-long-enough-password",
                "description": "Researcher requesting access",
            },
        )
        assert response.status_code == 200
        data = response.json()
        assert data["id"] is not None and len(data["id"]) > 0
        assert data["name"] == "John Doe"
        assert data["email"] == "john.doe@openwebui.com"
        assert data["role"] in ["admin", "user", "pending"]
        assert data["profile_image_url"] == "/user.png"
        assert data["token"] is not None and len(data["token"]) > 0
        assert data["token_type"] == "Bearer"

    def test_add_user(self):
        with mock_webui_user():
            response = self.fast_api_client.post(
                self.create_url("/add"),
                json={
                    "name": "John Doe 2",
                    "email": "john.doe2@openwebui.com",
                    "password": "another-long-password",
                    "role": "admin",
                },
            )
        assert response.status_code == 200
        data = response.json()
        assert data["id"] is not None and len(data["id"]) > 0
        assert data["name"] == "John Doe 2"
        assert data["email"] == "john.doe2@openwebui.com"
        assert data["role"] == "user"
        assert data["profile_image_url"] == "/user.png"
        assert data["token"] is not None and len(data["token"]) > 0
        assert data["token_type"] == "Bearer"

    def test_get_admin_details(self):
        self.auths.insert_new_auth(
            email="john.doe@openwebui.com",
            password="password",
            name="John Doe",
            profile_image_url="/user.png",
            role="admin",
        )
        with mock_webui_user():
            response = self.fast_api_client.get(self.create_url("/admin/details"))

        assert response.status_code == 200
        assert response.json() == {
            "name": "John Doe",
            "email": "john.doe@openwebui.com",
        }

    def test_create_api_key_(self):
        user = self.auths.insert_new_auth(
            email="john.doe@openwebui.com",
            password="password",
            name="John Doe",
            profile_image_url="/user.png",
            role="admin",
        )
        with mock_webui_user(id=user.id):
            response = self.fast_api_client.post(self.create_url("/api_key"))
        assert response.status_code == 200
        data = response.json()
        assert data["api_key"] is not None
        assert len(data["api_key"]) > 0

    def test_delete_api_key(self):
        user = self.auths.insert_new_auth(
            email="john.doe@openwebui.com",
            password="password",
            name="John Doe",
            profile_image_url="/user.png",
            role="admin",
        )
        self.users.update_user_api_key_by_id(user.id, "abc")
        with mock_webui_user(id=user.id):
            response = self.fast_api_client.delete(self.create_url("/api_key"))
        assert response.status_code == 200
        assert response.json() == True
        db_user = self.users.get_user_by_id(user.id)
        assert db_user.api_key is None

    def test_get_api_key(self):
        user = self.auths.insert_new_auth(
            email="john.doe@openwebui.com",
            password="password",
            name="John Doe",
            profile_image_url="/user.png",
            role="admin",
        )
        self.users.update_user_api_key_by_id(user.id, "abc")
        with mock_webui_user(id=user.id):
            response = self.fast_api_client.get(self.create_url("/api_key"))
        assert response.status_code == 200
        assert response.json() == {"api_key": "abc"}

    def _signup(self, password, email="jo@openwebui.com"):
        self.fast_api_client.app.state.config.ENABLE_SIGNUP = True
        return self.fast_api_client.post(
            self.create_url("/signup"),
            json={"name": "Jo", "email": email, "password": password},
        )

    def test_signup_refuses_a_short_password(self):
        response = self._signup("x" * 11, "short-signup@openwebui.com")
        assert response.status_code == 400
        assert "at least 12 characters" in response.json()["detail"]
        assert self.users.get_user_by_email("short-signup@openwebui.com") is None
        assert self._signup("x" * 12, "ok-signup@openwebui.com").status_code == 200

    def test_refused_password_does_not_use_up_first_user_signup(self):
        from unittest.mock import patch

        with patch("open_webui.routers.auths.Users.get_num_users", return_value=0):
            assert self._signup("short", "first@openwebui.com").status_code == 400
        assert self.fast_api_client.app.state.config.ENABLE_SIGNUP is True

    def test_signup_refuses_a_password_over_72_bytes(self):
        assert self._signup("x" * 73, "long1@openwebui.com").status_code == 400
        # 74 bytes but only 37 characters
        assert self._signup("é" * 37, "long2@openwebui.com").status_code == 400
        assert self._signup("x" * 72, "long3@openwebui.com").status_code == 200

    def test_add_user_refuses_a_short_password(self):
        with mock_webui_user():
            response = self.fast_api_client.post(
                self.create_url("/add"),
                json={
                    "name": "Short",
                    "email": "short@openwebui.com",
                    "password": "short",
                    "role": "user",
                },
            )
        assert response.status_code == 400
        assert self.users.get_user_by_email("short@openwebui.com") is None

    def test_update_password_refuses_a_short_new_password(self):
        from open_webui.utils.auth import get_password_hash

        user = self.auths.insert_new_auth(
            email="pw@openwebui.com",
            password=get_password_hash("old-long-password"),
            name="Pw",
            profile_image_url="/user.png",
            role="user",
        )
        with mock_webui_user(id=user.id, email="pw@openwebui.com"):
            short = self.fast_api_client.post(
                self.create_url("/update/password"),
                json={"password": "old-long-password", "new_password": "short"},
            )
            ok = self.fast_api_client.post(
                self.create_url("/update/password"),
                json={"password": "old-long-password", "new_password": "new-long-password"},
            )
        assert short.status_code == 400
        assert "at least 12 characters" in short.json()["detail"]
        assert ok.status_code == 200
        assert self.auths.authenticate_user("pw@openwebui.com", "new-long-password")

    def test_short_existing_password_can_still_sign_in(self):
        from open_webui.utils.auth import get_password_hash

        self.auths.insert_new_auth(
            email="old@openwebui.com",
            password=get_password_hash("abc"),
            name="Old",
            profile_image_url="/user.png",
            role="user",
        )
        response = self.fast_api_client.post(
            self.create_url("/signin"),
            json={"email": "old@openwebui.com", "password": "abc"},
        )
        assert response.status_code == 200

    def test_admin_cannot_set_a_short_password(self):
        from open_webui.utils.auth import get_password_hash

        user = self.auths.insert_new_auth(
            email="target@openwebui.com",
            password=get_password_hash("target-long-password"),
            name="Target",
            profile_image_url="/user.png",
            role="user",
        )
        with mock_webui_user(id="admin-1", role="admin"):
            response = self.fast_api_client.post(
                f"/api/v1/users/{user.id}/update",
                json={
                    "name": "Target",
                    "email": "target@openwebui.com",
                    "profile_image_url": "/user.png",
                    "password": "short",
                },
            )
        assert response.status_code == 400
        assert self.auths.authenticate_user("target@openwebui.com", "target-long-password")
