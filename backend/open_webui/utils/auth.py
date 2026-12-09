import logging
import jwt
import base64
import hmac
import hashlib
import requests
import os


from datetime import datetime, timedelta
import pytz
from pytz import UTC
from typing import Optional, Union, List, Dict

from open_webui.models.api_keys import (
    ADMIN_ONLY_SCOPES,
    ApiKeys,
    required_scope,
    scopes_allow,
)
from open_webui.models.users import Users
from open_webui.utils.misc import parse_duration

from open_webui.constants import ERROR_MESSAGES, MAX_PASSWORD_BYTES, MIN_PASSWORD_LENGTH
from open_webui.env import (
    WEBUI_SECRET_KEY,
    TRUSTED_SIGNATURE_KEY,
    STATIC_DIR,
    SRC_LOG_LEVELS,
)

from fastapi import BackgroundTasks, Depends, HTTPException, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from passlib.context import CryptContext


logging.getLogger("passlib").setLevel(logging.ERROR)

log = logging.getLogger(__name__)
log.setLevel(SRC_LOG_LEVELS["OAUTH"])

SESSION_SECRET = WEBUI_SECRET_KEY
ALGORITHM = "HS256"
# No sign-in token lives longer than this, whatever JWT_EXPIRES_IN says.
MAX_TOKEN_LIFETIME = timedelta(days=90)

##############
# Auth Utils
##############


def verify_signature(payload: str, signature: str) -> bool:
    """
    Verifies the HMAC signature of the received payload.
    """
    try:
        expected_signature = base64.b64encode(
            hmac.new(TRUSTED_SIGNATURE_KEY, payload.encode(), hashlib.sha256).digest()
        ).decode()

        # Compare securely to prevent timing attacks
        return hmac.compare_digest(expected_signature, signature)

    except Exception:
        return False


def override_static(path: str, content: str):
    # Ensure path is safe
    if "/" in path or ".." in path:
        log.error(f"Invalid path: {path}")
        return

    file_path = os.path.join(STATIC_DIR, path)
    os.makedirs(os.path.dirname(file_path), exist_ok=True)

    with open(file_path, "wb") as f:
        f.write(base64.b64decode(content))  # Convert Base64 back to raw binary


def get_license_data(app, key):
    if key:
        try:
            res = requests.post(
                "https://api.openwebui.com/api/v1/license/",
                json={"key": key, "version": "1"},
                timeout=5,
            )

            if getattr(res, "ok", False):
                payload = getattr(res, "json", lambda: {})()
                for k, v in payload.items():
                    if k == "resources":
                        for p, c in v.items():
                            globals().get("override_static", lambda a, b: None)(p, c)
                    elif k == "count":
                        setattr(app.state, "USER_COUNT", v)
                    elif k == "name":
                        setattr(app.state, "WEBUI_NAME", v)
                    elif k == "metadata":
                        setattr(app.state, "LICENSE_METADATA", v)
                return True
            else:
                log.error(
                    f"License: retrieval issue: {getattr(res, 'text', 'unknown error')}"
                )
        except Exception as ex:
            log.exception(f"License: Uncaught Exception: {ex}")
    return False


bearer_security = HTTPBearer(auto_error=False)
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


def verify_password(plain_password, hashed_password):
    return (
        pwd_context.verify(plain_password, hashed_password) if hashed_password else None
    )


def validate_new_password(password: str) -> None:
    """Raise a 400 unless this is an acceptable password for someone to choose.

    Call it where a person sets a password. Sign-in must not use it, since
    existing passwords may be shorter, and generated or operator-set ones
    (OAuth, trusted header, BOOTSTRAP_ADMIN_PASSWORD) skip it.
    """
    password = password or ""
    if len(password) < MIN_PASSWORD_LENGTH:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=ERROR_MESSAGES.PASSWORD_TOO_SHORT)
    if len(password.encode("utf-8")) > MAX_PASSWORD_BYTES:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=ERROR_MESSAGES.PASSWORD_TOO_LONG)


def get_password_hash(password):
    return pwd_context.hash(password)


def token_lifetime(setting: str) -> timedelta:
    """JWT_EXPIRES_IN as a lifetime: no expiry (-1, 0) or anything longer than
    MAX_TOKEN_LIFETIME becomes MAX_TOKEN_LIFETIME."""
    lifetime = parse_duration(setting)
    if not lifetime or lifetime <= timedelta(0):
        return MAX_TOKEN_LIFETIME
    return min(lifetime, MAX_TOKEN_LIFETIME)


def create_token(data: dict, expires_delta: Union[timedelta, None] = None) -> str:
    payload = data.copy()
    now = datetime.now(UTC)
    payload["iat"] = now

    exp = now + expires_delta if expires_delta else payload.get("exp")
    if isinstance(exp, (int, float)):
        exp = datetime.fromtimestamp(exp, UTC)
    latest = now + MAX_TOKEN_LIFETIME
    payload["exp"] = min(exp, latest) if exp else latest

    encoded_jwt = jwt.encode(payload, SESSION_SECRET, algorithm=ALGORITHM)
    return encoded_jwt


def decode_token(token: str) -> Optional[dict]:
    try:
        decoded = jwt.decode(token, SESSION_SECRET, algorithms=[ALGORITHM])
        return decoded
    except Exception:
        return None


def get_user_from_token(token: str):
    """The token's user, or None if the token is invalid or was issued before
    the user's sign-out-everywhere cutoff."""
    data = decode_token(token)
    if not data or "id" not in data:
        return None
    user = Users.get_user_by_id(data["id"])
    cutoff = user.tokens_valid_after if user else None
    if cutoff and data.get("iat", 0) < cutoff:
        return None
    return user


def extract_token_from_auth_header(auth_header: str):
    return auth_header[len("Bearer ") :]


def get_http_authorization_cred(auth_header: Optional[str]):
    if not auth_header:
        return None
    try:
        scheme, credentials = auth_header.split(" ")
        return HTTPAuthorizationCredentials(scheme=scheme, credentials=credentials)
    except Exception:
        return None


def get_current_user(
    request: Request,
    background_tasks: BackgroundTasks,
    auth_token: HTTPAuthorizationCredentials = Depends(bearer_security),
):
    token = None

    if auth_token is not None:
        token = auth_token.credentials

    if token is None and "token" in request.cookies:
        token = request.cookies.get("token")

    if token is None:
        raise HTTPException(status_code=403, detail="Not authenticated")

    # auth by api key
    if token.startswith("sk-"):
        if not request.state.enable_api_key:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN, detail=ERROR_MESSAGES.API_KEY_NOT_ALLOWED
            )

        if request.app.state.config.ENABLE_API_KEY_ENDPOINT_RESTRICTIONS:
            allowed_paths = [
                path.strip()
                for path in str(
                    request.app.state.config.API_KEY_ALLOWED_ENDPOINTS
                ).split(",")
            ]

            # Check if the request path matches any allowed endpoint.
            if not any(
                request.url.path == allowed
                or request.url.path.startswith(allowed + "/")
                for allowed in allowed_paths
            ):
                raise HTTPException(
                    status.HTTP_403_FORBIDDEN, detail=ERROR_MESSAGES.API_KEY_NOT_ALLOWED
                )

        user = get_current_user_by_api_key(token, request)
        return _with_effective_role(user, request)

    # auth by jwt token
    user = get_user_from_token(token)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=ERROR_MESSAGES.INVALID_TOKEN,
        )
    # Refresh the user's last active timestamp asynchronously
    # to prevent blocking the request
    if background_tasks:
        background_tasks.add_task(Users.update_user_last_active_by_id, user.id)
    return _with_effective_role(user, request)


def _with_effective_role(user, request: Request):
    from open_webui.utils.organizations import apply_effective_user_role

    return apply_effective_user_role(user, request)


def required_key_scope(request: Request) -> Optional[str]:
    route = request.scope.get("route")
    return required_scope(
        getattr(route, "path", None),
        getattr(route, "tags", None) or [],
        request.method,
    )


def get_current_user_by_api_key(api_key: str, request: Request):
    from open_webui.utils.organizations import is_platform_admin

    key = ApiKeys.get_by_key(api_key)
    user = Users.get_user_by_id(key.user_id) if key and not key.expired else None
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=ERROR_MESSAGES.INVALID_TOKEN,
        )
    needed = required_key_scope(request)
    # Only a limited key's admin scopes need the owner's admin status checked.
    is_admin = bool(set(key.scopes) & ADMIN_ONLY_SCOPES) and is_platform_admin(user.id)
    if not scopes_allow(key.scopes, needed, is_admin):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, detail=ERROR_MESSAGES.API_KEY_SCOPE_NOT_ALLOWED
        )
    request.state.api_key_id = key.id
    Users.update_user_last_active_by_id(user.id)
    return user


def get_verified_user(user=Depends(get_current_user)):
    if user.role not in {"user", "admin"}:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=ERROR_MESSAGES.ACCESS_PROHIBITED,
        )
    return user


def refuse_api_key(request: Request) -> None:
    """For what only a signed-in person may do: making keys, and changing who can
    sign in. Otherwise a key could turn itself into a sign-in, make new keys,
    and outlive its own expiry."""
    if getattr(request.state, "api_key_id", None):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, detail=ERROR_MESSAGES.API_KEY_NOT_ALLOWED_HERE
        )


def get_signed_in_user(request: Request, user=Depends(get_verified_user)):
    """A verified user who signed in, not one using an API key."""
    refuse_api_key(request)
    return user


def get_admin_user(user=Depends(get_current_user)):
    if user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=ERROR_MESSAGES.ACCESS_PROHIBITED,
        )
    return user
