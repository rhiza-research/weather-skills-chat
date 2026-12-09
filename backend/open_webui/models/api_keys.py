import hmac
import secrets
import time
import uuid
from typing import Optional

from open_webui.internal.db import Base, JSONField, get_db
from open_webui.utils.tokens import hash_token
from pydantic import BaseModel, ConfigDict
from sqlalchemy import BigInteger, Column, Text

MAX_TTL_DAYS = 365
DAY_SECONDS = 24 * 60 * 60

SCOPE_CHATS_READ = "chats:read"
SCOPE_CHATS_WRITE = "chats:write"
SCOPE_ARTIFACTS_READ = "artifacts:read"
SCOPE_ARTIFACTS_WRITE = "artifacts:write"
SCOPE_USERS_READ = "users:read"
SCOPE_USERS_WRITE = "users:write"
SCOPE_ADMIN_READ = "admin:read"
SCOPE_ADMIN_WRITE = "admin:write"
# Only platform admins can give a key these, and they stop working if the owner
# stops being one.
ADMIN_ONLY_SCOPES = {
    SCOPE_USERS_READ,
    SCOPE_USERS_WRITE,
    SCOPE_ADMIN_READ,
    SCOPE_ADMIN_WRITE,
}
SCOPES = {
    SCOPE_CHATS_READ,
    SCOPE_CHATS_WRITE,
    SCOPE_ARTIFACTS_READ,
    SCOPE_ARTIFACTS_WRITE,
} | ADMIN_ONLY_SCOPES
# Every scope a platform admin's key can hold, without the ones chats imply.
ALL_ADMIN_SCOPES = sorted({SCOPE_CHATS_READ, SCOPE_CHATS_WRITE} | ADMIN_ONLY_SCOPES)
# A scope on chats covers the artifacts of those chats too.
IMPLIED_SCOPES = {
    SCOPE_CHATS_READ: {SCOPE_ARTIFACTS_READ},
    SCOPE_CHATS_WRITE: {SCOPE_ARTIFACTS_WRITE},
}

# The scope resource of each router tag. No key can use routes outside these.
TAG_RESOURCES = {
    "chats": "chats",
    "artifacts": "artifacts",
    "users": "users",
    "groups": "users",
    "organizations": "users",
    "invitations": "users",
    "configs": "admin",
    "models": "admin",
    "skills": "admin",
}
# Admin settings routes in routers that also serve other things.
ADMIN_SETTINGS_PATHS = {
    "/api/v1/auths/admin/config",
    "/api/v1/auths/admin/config/ldap",
    "/api/v1/audio/config",
    "/api/v1/audio/config/update",
    "/api/v1/images/config",
    "/api/v1/images/config/update",
    "/api/v1/images/config/url/verify",
    "/api/v1/images/image/config",
    "/api/v1/images/image/config/update",
    "/api/v1/retrieval/config",
    "/api/v1/retrieval/config/update",
    "/api/v1/retrieval/embedding",
    "/api/v1/retrieval/embedding/update",
    "/api/v1/retrieval/reranking",
    "/api/v1/retrieval/reranking/update",
    "/openai/config",
    "/openai/config/update",
    "/api/v1/tasks/config",
    "/api/v1/tasks/config/update",
    "/api/v1/evaluations/config",
    "/api/webhook",
}
# Routes that change who can sign in, which no key may use whatever its scopes,
# so a key can't turn itself into a sign-in that makes new keys. Routes that do
# this only for some requests check with refuse_api_key instead.
SIGN_IN_ROUTES = {
    ("POST", "/api/v1/auths/admin/config"),
    ("POST", "/api/v1/auths/admin/config/ldap"),
    ("POST", "/api/v1/auths/admin/config/ldap/server"),
    # Import replaces every setting, the sign-in ones included.
    ("POST", "/api/v1/configs/import"),
    # Password reset and invitation links go out through this mail server.
    ("POST", "/api/v1/configs/email_tool"),
    # A tool server with session auth is sent the session of whoever uses it.
    ("POST", "/api/v1/configs/tool_servers"),
    ("POST", "/api/v1/users/update/role"),
}

# The id of the key BOOTSTRAP_ADMIN_API_KEY sets, so a changed value replaces it.
BOOTSTRAP_KEY_ID = "bootstrap-admin"


def key_prefix(key: str) -> str:
    """The start of a key: stored to find it and shown to tell keys apart.
    Never more than half the key, so a short operator-set key isn't exposed."""
    return key[: min(11, len(key) // 2)]


def hash_key(key: str, salt: str) -> str:
    return hash_token(salt + key)


def generate_key() -> str:
    return f"sk-{secrets.token_urlsafe(32)}"


def required_scope(route_path: Optional[str], tags: list[str], method: str):
    """The scope a key needs for a request, or None if no key may make it."""
    if (method, route_path) in SIGN_IN_ROUTES:
        return None
    access = "read" if method in ("GET", "HEAD") else "write"
    if route_path in ADMIN_SETTINGS_PATHS:
        return f"admin:{access}"
    for tag in tags:
        if tag in TAG_RESOURCES:
            return f"{TAG_RESOURCES[tag]}:{access}"
    return None


def scopes_allow(scopes: list[str], needed: Optional[str], is_admin: bool) -> bool:
    """needed is None for a request no scope covers."""
    if not is_admin:
        scopes = [s for s in scopes if s not in ADMIN_ONLY_SCOPES]
    granted = set(scopes)
    for scope in scopes:
        granted |= IMPLIED_SCOPES.get(scope, set())
    return needed in granted


class ApiKey(Base):
    __tablename__ = "api_key"

    id = Column(Text, primary_key=True)
    # The migration adds the foreign key to user.id.
    user_id = Column(Text, nullable=False, index=True)
    name = Column(Text, nullable=False)
    prefix = Column(Text, nullable=False, index=True)
    salt = Column(Text, nullable=False)
    key_hash = Column(Text, nullable=False)
    scopes = Column(JSONField, nullable=False)
    expires_at = Column(BigInteger, nullable=False)
    created_at = Column(BigInteger, nullable=False)


class ApiKeyModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    name: str
    prefix: str
    scopes: list[str]
    expires_at: int
    created_at: int

    @property
    def expired(self) -> bool:
        return self.expires_at <= int(time.time())


class ApiKeysTable:
    def create(
        self, user_id: str, name: str, scopes: list[str], ttl_days: int
    ) -> tuple[ApiKeyModel, str]:
        """Returns the key itself. This is the only time it exists in plain text."""
        key = generate_key()
        expires_at = int(time.time()) + ttl_days * DAY_SECONDS
        return self.put(str(uuid.uuid4()), user_id, name, key, scopes, expires_at), key

    def put(
        self,
        key_id: str,
        user_id: str,
        name: str,
        key: str,
        scopes: list[str],
        expires_at: int,
    ) -> ApiKeyModel:
        """Insert the key, or replace the one with this id."""
        salt = secrets.token_hex(16)
        with get_db() as db:
            row = db.get(ApiKey, key_id) or ApiKey(id=key_id)
            row.user_id = user_id
            row.name = name
            row.prefix = key_prefix(key)
            row.salt = salt
            row.key_hash = hash_key(key, salt)
            row.scopes = scopes
            row.expires_at = expires_at
            row.created_at = int(time.time())
            db.add(row)
            db.commit()
            db.refresh(row)
            return ApiKeyModel.model_validate(row)

    def get_by_key(self, key: str) -> Optional[ApiKeyModel]:
        """The key's row, expired or not."""
        with get_db() as db:
            for row in db.query(ApiKey).filter_by(prefix=key_prefix(key)).all():
                if hmac.compare_digest(hash_key(key, row.salt), row.key_hash):
                    return ApiKeyModel.model_validate(row)
        return None

    def list_by_user(self, user_id: str) -> list[ApiKeyModel]:
        with get_db() as db:
            rows = (
                db.query(ApiKey)
                .filter_by(user_id=user_id)
                .order_by(ApiKey.created_at.desc())
                .all()
            )
            return [ApiKeyModel.model_validate(row) for row in rows]

    def delete(self, key_id: str, user_id: Optional[str] = None) -> bool:
        """With user_id, deletes the key only if it belongs to that user."""
        with get_db() as db:
            query = db.query(ApiKey).filter_by(id=key_id)
            if user_id is not None:
                query = query.filter_by(user_id=user_id)
            deleted = query.delete()
            db.commit()
            return deleted > 0

    def delete_by_user(self, user_id: str) -> None:
        with get_db() as db:
            db.query(ApiKey).filter_by(user_id=user_id).delete()
            db.commit()


ApiKeys = ApiKeysTable()
