import re
import uuid
import time
import datetime
import logging
from aiohttp import ClientSession

from open_webui.models.auths import (
    AddUserForm,
    Auths,
    Token,
    LdapForm,
    SigninForm,
    SigninResponse,
    SignupForm,
    UpdatePasswordForm,
    UpdateProfileForm,
    UserResponse,
)
from open_webui.models.api_keys import (
    ADMIN_ONLY_SCOPES,
    MAX_TTL_DAYS,
    SCOPE_FULL,
    SCOPES,
    ApiKeyModel,
    ApiKeys,
)
from open_webui.models.password_resets import PasswordResets
from open_webui.models.users import Users

from open_webui.constants import ERROR_MESSAGES, WEBHOOK_MESSAGES
from open_webui.env import (
    WEBUI_AUTH,
    WEBUI_AUTH_TRUSTED_EMAIL_HEADER,
    WEBUI_AUTH_TRUSTED_NAME_HEADER,
    WEBUI_AUTH_COOKIE_SAME_SITE,
    WEBUI_AUTH_COOKIE_SECURE,
    SRC_LOG_LEVELS,
)
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from fastapi.responses import RedirectResponse, Response
from open_webui.config import OPENID_PROVIDER_URL, ENABLE_OAUTH_SIGNUP, ENABLE_LDAP
from pydantic import BaseModel, Field
from open_webui.utils.misc import validate_email_format
from open_webui.utils.auth import (
    create_token,
    decode_token,
    get_admin_user,
    get_http_authorization_cred,
    get_verified_user,
    get_current_user,
    get_password_hash,
    get_signed_in_user,
    token_lifetime,
    validate_new_password,
)
from open_webui.utils.webhook import post_webhook
from open_webui.utils.app_email import (
    deliver_password_changed_email,
    deliver_password_reset_email,
    smtp_is_configured,
)
from open_webui.utils.access_control import get_permissions

from typing import Optional, List

from ssl import CERT_REQUIRED, PROTOCOL_TLS

if ENABLE_LDAP.value:
    from ldap3 import Server, Connection, NONE, Tls
    from ldap3.utils.conv import escape_filter_chars

router = APIRouter()

log = logging.getLogger(__name__)
log.setLevel(SRC_LOG_LEVELS["MAIN"])

############################
# GetSessionUser
############################


class SessionUserResponse(Token, UserResponse):
    expires_at: Optional[int] = None
    permissions: Optional[dict] = None


@router.get("/", response_model=SessionUserResponse)
def get_session_user(
    request: Request, response: Response, user=Depends(get_current_user)
):
    # A key would get a sign-in with no expiry of its own, which could make
    # new keys. Not get_signed_in_user: pending users need this route.
    if getattr(request.state, "api_key_id", None):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, detail=ERROR_MESSAGES.API_KEY_NOT_ALLOWED_HERE
        )
    # The new token keeps the presented token's expiry, so a valid token
    # can't be renewed forever; only signing in starts a new period.
    cred = get_http_authorization_cred(request.headers.get("Authorization"))
    presented = cred.credentials if cred else request.cookies.get("token")
    exp = (decode_token(presented) or {}).get("exp") if presented else None
    if exp:
        token = create_token(data={"id": user.id, "exp": exp})
    else:
        token = create_token(
            data={"id": user.id},
            expires_delta=token_lifetime(request.app.state.config.JWT_EXPIRES_IN),
        )
    expires_at = decode_token(token)["exp"]
    datetime_expires_at = datetime.datetime.fromtimestamp(
        expires_at, datetime.timezone.utc
    )

    # Set the cookie token
    response.set_cookie(
        key="token",
        value=token,
        expires=datetime_expires_at,
        httponly=True,  # Ensures the cookie is not accessible via JavaScript
        samesite=WEBUI_AUTH_COOKIE_SAME_SITE,
        secure=WEBUI_AUTH_COOKIE_SECURE,
    )

    user_permissions = get_permissions(
        user.id, request.app.state.config.USER_PERMISSIONS
    )

    return {
        "token": token,
        "token_type": "Bearer",
        "expires_at": expires_at,
        "id": user.id,
        "email": user.email,
        "name": user.name,
        "role": user.role,
        "profile_image_url": user.profile_image_url,
        "permissions": user_permissions,
    }


############################
# Update Profile
############################


@router.post("/update/profile", response_model=UserResponse)
async def update_profile(
    form_data: UpdateProfileForm, session_user=Depends(get_verified_user)
):
    if session_user:
        user = Users.update_user_by_id(
            session_user.id,
            {"profile_image_url": form_data.profile_image_url, "name": form_data.name},
        )
        if user:
            return user
        else:
            raise HTTPException(400, detail=ERROR_MESSAGES.DEFAULT())
    else:
        raise HTTPException(400, detail=ERROR_MESSAGES.INVALID_CRED)


############################
# Update Password
############################


@router.post("/update/password", response_model=SessionUserResponse)
async def update_password(
    request: Request,
    response: Response,
    form_data: UpdatePasswordForm,
    session_user=Depends(get_current_user),
):
    if WEBUI_AUTH_TRUSTED_EMAIL_HEADER:
        raise HTTPException(400, detail=ERROR_MESSAGES.ACTION_PROHIBITED)
    if session_user:
        user = Auths.authenticate_user(session_user.email, form_data.password)

        if user:
            validate_new_password(form_data.new_password)
            hashed = get_password_hash(form_data.new_password)
            if not Auths.update_user_password_by_id(user.id, hashed):
                raise HTTPException(400, detail=ERROR_MESSAGES.DEFAULT())
            # Sign out other devices; this browser gets the new token.
            Users.end_sessions_by_id(user.id)
            return get_session_user(request, response, session_user)
        else:
            raise HTTPException(400, detail=ERROR_MESSAGES.INVALID_PASSWORD)
    else:
        raise HTTPException(400, detail=ERROR_MESSAGES.INVALID_CRED)


############################
# LDAP Authentication
############################
@router.post("/ldap", response_model=SessionUserResponse)
async def ldap_auth(request: Request, response: Response, form_data: LdapForm):
    ENABLE_LDAP = request.app.state.config.ENABLE_LDAP
    LDAP_SERVER_LABEL = request.app.state.config.LDAP_SERVER_LABEL
    LDAP_SERVER_HOST = request.app.state.config.LDAP_SERVER_HOST
    LDAP_SERVER_PORT = request.app.state.config.LDAP_SERVER_PORT
    LDAP_ATTRIBUTE_FOR_MAIL = request.app.state.config.LDAP_ATTRIBUTE_FOR_MAIL
    LDAP_ATTRIBUTE_FOR_USERNAME = request.app.state.config.LDAP_ATTRIBUTE_FOR_USERNAME
    LDAP_SEARCH_BASE = request.app.state.config.LDAP_SEARCH_BASE
    LDAP_SEARCH_FILTERS = request.app.state.config.LDAP_SEARCH_FILTERS
    LDAP_APP_DN = request.app.state.config.LDAP_APP_DN
    LDAP_APP_PASSWORD = request.app.state.config.LDAP_APP_PASSWORD
    LDAP_USE_TLS = request.app.state.config.LDAP_USE_TLS
    LDAP_CA_CERT_FILE = request.app.state.config.LDAP_CA_CERT_FILE
    LDAP_CIPHERS = (
        request.app.state.config.LDAP_CIPHERS
        if request.app.state.config.LDAP_CIPHERS
        else "ALL"
    )

    if not ENABLE_LDAP:
        raise HTTPException(400, detail="LDAP authentication is not enabled")

    try:
        tls = Tls(
            validate=CERT_REQUIRED,
            version=PROTOCOL_TLS,
            ca_certs_file=LDAP_CA_CERT_FILE,
            ciphers=LDAP_CIPHERS,
        )
    except Exception as e:
        log.error(f"TLS configuration error: {str(e)}")
        raise HTTPException(400, detail="Failed to configure TLS for LDAP connection.")

    try:
        server = Server(
            host=LDAP_SERVER_HOST,
            port=LDAP_SERVER_PORT,
            get_info=NONE,
            use_ssl=LDAP_USE_TLS,
            tls=tls,
        )
        connection_app = Connection(
            server,
            LDAP_APP_DN,
            LDAP_APP_PASSWORD,
            auto_bind="NONE",
            authentication="SIMPLE" if LDAP_APP_DN else "ANONYMOUS",
        )
        if not connection_app.bind():
            raise HTTPException(400, detail="Application account bind failed")

        search_success = connection_app.search(
            search_base=LDAP_SEARCH_BASE,
            search_filter=f"(&({LDAP_ATTRIBUTE_FOR_USERNAME}={escape_filter_chars(form_data.user.lower())}){LDAP_SEARCH_FILTERS})",
            attributes=[
                f"{LDAP_ATTRIBUTE_FOR_USERNAME}",
                f"{LDAP_ATTRIBUTE_FOR_MAIL}",
                "cn",
            ],
        )

        if not search_success:
            raise HTTPException(400, detail="User not found in the LDAP server")

        entry = connection_app.entries[0]
        username = str(entry[f"{LDAP_ATTRIBUTE_FOR_USERNAME}"]).lower()
        email = entry[f"{LDAP_ATTRIBUTE_FOR_MAIL}"].value  # retrive the Attribute value
        if not email:
            raise HTTPException(400, "User does not have a valid email address.")
        elif isinstance(email, str):
            email = email.lower()
        elif isinstance(email, list):
            email = email[0].lower()
        else:
            email = str(email).lower()

        cn = str(entry["cn"])
        user_dn = entry.entry_dn

        if username == form_data.user.lower():
            connection_user = Connection(
                server,
                user_dn,
                form_data.password,
                auto_bind="NONE",
                authentication="SIMPLE",
            )
            if not connection_user.bind():
                raise HTTPException(400, "Authentication failed.")

            user = Users.get_user_by_email(email)
            if not user:
                try:
                    user_count = Users.get_num_users()

                    role = (
                        "user"
                        if user_count == 0
                        else request.app.state.config.DEFAULT_USER_ROLE
                    )
                    if role == "admin":
                        role = "user"

                    user = Auths.insert_new_auth(
                        email=email,
                        password=str(uuid.uuid4()),
                        name=cn,
                        role=role,
                    )

                    if not user:
                        raise HTTPException(
                            500, detail=ERROR_MESSAGES.CREATE_USER_ERROR
                        )

                except HTTPException:
                    raise
                except Exception as err:
                    log.error(f"LDAP user creation error: {str(err)}")
                    raise HTTPException(
                        500, detail="Internal error occurred during LDAP user creation."
                    )

            user = Auths.authenticate_user_by_trusted_header(email)

            if user:
                token = create_token(
                    data={"id": user.id},
                    expires_delta=token_lifetime(
                        request.app.state.config.JWT_EXPIRES_IN
                    ),
                )

                # Set the cookie token
                response.set_cookie(
                    key="token",
                    value=token,
                    httponly=True,  # Ensures the cookie is not accessible via JavaScript
                )

                user_permissions = get_permissions(
                    user.id, request.app.state.config.USER_PERMISSIONS
                )

                return {
                    "token": token,
                    "token_type": "Bearer",
                    "id": user.id,
                    "email": user.email,
                    "name": user.name,
                    "role": user.role,
                    "profile_image_url": user.profile_image_url,
                    "permissions": user_permissions,
                }
            else:
                raise HTTPException(400, detail=ERROR_MESSAGES.INVALID_CRED)
        else:
            raise HTTPException(400, "User record mismatch.")
    except Exception as e:
        log.error(f"LDAP authentication error: {str(e)}")
        raise HTTPException(400, detail="LDAP authentication failed.")


############################
# SignIn
############################


@router.post("/signin", response_model=SessionUserResponse)
async def signin(request: Request, response: Response, form_data: SigninForm):
    if WEBUI_AUTH_TRUSTED_EMAIL_HEADER:
        if WEBUI_AUTH_TRUSTED_EMAIL_HEADER not in request.headers:
            raise HTTPException(400, detail=ERROR_MESSAGES.INVALID_TRUSTED_HEADER)

        trusted_email = request.headers[WEBUI_AUTH_TRUSTED_EMAIL_HEADER].lower()
        trusted_name = trusted_email
        if WEBUI_AUTH_TRUSTED_NAME_HEADER:
            trusted_name = request.headers.get(
                WEBUI_AUTH_TRUSTED_NAME_HEADER, trusted_email
            )
        if not Users.get_user_by_email(trusted_email.lower()):
            await signup(
                request,
                response,
                SignupForm(
                    email=trusted_email, password=str(uuid.uuid4()), name=trusted_name
                ),
            )
        user = Auths.authenticate_user_by_trusted_header(trusted_email)
    elif WEBUI_AUTH == False:
        admin_email = "admin@localhost"
        admin_password = "admin"

        if Users.get_user_by_email(admin_email.lower()):
            user = Auths.authenticate_user(admin_email.lower(), admin_password)
        else:
            if Users.get_num_users() != 0:
                raise HTTPException(400, detail=ERROR_MESSAGES.EXISTING_USERS)

            await signup(
                request,
                response,
                SignupForm(email=admin_email, password=admin_password, name="User"),
            )

            user = Auths.authenticate_user(admin_email.lower(), admin_password)
    else:
        user = Auths.authenticate_user(form_data.email.lower(), form_data.password)

    if user:

        expires_delta = token_lifetime(request.app.state.config.JWT_EXPIRES_IN)
        expires_at = None
        if expires_delta:
            expires_at = int(time.time()) + int(expires_delta.total_seconds())

        token = create_token(
            data={"id": user.id},
            expires_delta=expires_delta,
        )

        datetime_expires_at = (
            datetime.datetime.fromtimestamp(expires_at, datetime.timezone.utc)
            if expires_at
            else None
        )

        # Set the cookie token
        response.set_cookie(
            key="token",
            value=token,
            expires=datetime_expires_at,
            httponly=True,  # Ensures the cookie is not accessible via JavaScript
            samesite=WEBUI_AUTH_COOKIE_SAME_SITE,
            secure=WEBUI_AUTH_COOKIE_SECURE,
        )

        user_permissions = get_permissions(
            user.id, request.app.state.config.USER_PERMISSIONS
        )

        return {
            "token": token,
            "token_type": "Bearer",
            "expires_at": expires_at,
            "id": user.id,
            "email": user.email,
            "name": user.name,
            "role": user.role,
            "profile_image_url": user.profile_image_url,
            "permissions": user_permissions,
        }
    else:
        raise HTTPException(400, detail=ERROR_MESSAGES.INVALID_CRED)


############################
# SignUp
############################


def _notify_admins_of_signup(request: Request, user, description: str) -> None:
    from open_webui.models.organizations import PLATFORM_ORG_ID
    from open_webui.utils.app_email import deliver_signup_alert
    from open_webui.utils.organizations import admin_emails

    signup_email = (user.email or "").strip().lower()
    recipients = admin_emails(PLATFORM_ORG_ID, exclude=signup_email)
    if not recipients:
        return
    deliver_signup_alert(
        request.app.state.config,
        recipients,
        user.name,
        signup_email,
        description,
    )


@router.post("/signup", response_model=SessionUserResponse)
async def signup(request: Request, response: Response, form_data: SignupForm):

    if WEBUI_AUTH:
        if (
            not request.app.state.config.ENABLE_SIGNUP
            or not request.app.state.config.ENABLE_LOGIN_FORM
        ):
            raise HTTPException(
                status.HTTP_403_FORBIDDEN, detail=ERROR_MESSAGES.ACCESS_PROHIBITED
            )
    else:
        if Users.get_num_users() != 0:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN, detail=ERROR_MESSAGES.ACCESS_PROHIBITED
            )

    user_count = Users.get_num_users()
    if not validate_email_format(form_data.email.lower()):
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, detail=ERROR_MESSAGES.INVALID_EMAIL_FORMAT
        )

    if Users.get_user_by_email(form_data.email.lower()):
        raise HTTPException(400, detail=ERROR_MESSAGES.EMAIL_TAKEN)

    # With auth off, the no-login admin is created here with a fixed password.
    # Check before anything below changes state, so a refused password does not
    # use up first-user signup.
    if WEBUI_AUTH:
        validate_new_password(form_data.password)

    # Only the signup form sends a description. Other callers of this
    # function (trusted-header sign-in, auth disabled) create accounts quietly.
    description = (form_data.description or "").strip()
    if len(description) > 2000:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            detail="Description must be 2000 characters or fewer.",
        )

    try:
        role = (
            "user" if user_count == 0 else request.app.state.config.DEFAULT_USER_ROLE
        )
        if role == "admin":
            role = "user"

        if user_count == 0:
            # Disable signup after the first user is created
            request.app.state.config.ENABLE_SIGNUP = False

        hashed = get_password_hash(form_data.password)
        user = Auths.insert_new_auth(
            form_data.email.lower(),
            hashed,
            form_data.name,
            form_data.profile_image_url,
            role,
        )

        if user:
            expires_delta = token_lifetime(request.app.state.config.JWT_EXPIRES_IN)
            expires_at = None
            if expires_delta:
                expires_at = int(time.time()) + int(expires_delta.total_seconds())

            token = create_token(
                data={"id": user.id},
                expires_delta=expires_delta,
            )

            datetime_expires_at = (
                datetime.datetime.fromtimestamp(expires_at, datetime.timezone.utc)
                if expires_at
                else None
            )

            # Set the cookie token
            response.set_cookie(
                key="token",
                value=token,
                expires=datetime_expires_at,
                httponly=True,  # Ensures the cookie is not accessible via JavaScript
                samesite=WEBUI_AUTH_COOKIE_SAME_SITE,
                secure=WEBUI_AUTH_COOKIE_SECURE,
            )

            if request.app.state.config.WEBHOOK_URL:
                post_webhook(
                    request.app.state.WEBUI_NAME,
                    request.app.state.config.WEBHOOK_URL,
                    WEBHOOK_MESSAGES.USER_SIGNUP(user.name),
                    {
                        "action": "signup",
                        "message": WEBHOOK_MESSAGES.USER_SIGNUP(user.name),
                        "user": user.model_dump_json(exclude_none=True),
                    },
                )

            if description and user_count > 0:
                Users.update_user_by_id(
                    user.id, {"info": {"signup_description": description}}
                )
                try:
                    _notify_admins_of_signup(request, user, description)
                except Exception:
                    log.exception("Failed to email admins about a new signup")

            user_permissions = get_permissions(
                user.id, request.app.state.config.USER_PERMISSIONS
            )

            return {
                "token": token,
                "token_type": "Bearer",
                "expires_at": expires_at,
                "id": user.id,
                "email": user.email,
                "name": user.name,
                "role": user.role,
                "profile_image_url": user.profile_image_url,
                "permissions": user_permissions,
            }
        else:
            raise HTTPException(500, detail=ERROR_MESSAGES.CREATE_USER_ERROR)
    except Exception as err:
        log.error(f"Signup error: {str(err)}")
        raise HTTPException(500, detail="An internal error occurred during signup.")


############################
# Password reset
############################


def password_reset_enabled(config) -> bool:
    return bool(
        WEBUI_AUTH
        and not WEBUI_AUTH_TRUSTED_EMAIL_HEADER
        and config.ENABLE_LOGIN_FORM
        and not config.ENABLE_LDAP
        and not smtp_is_configured(config)
        # Links are built from WEBUI_URL; its built-in default would email
        # links to localhost.
        and (config.WEBUI_URL or "").rstrip("/") not in ("", "http://localhost:3000")
    )


_RESET_WINDOW_SECONDS = 15 * 60
_RESET_MAX_PER_WINDOW = 10
_reset_attempts: dict[str, list[float]] = {}


def _limit_reset_attempts(request: Request) -> None:
    # shortcut: per-process memory, fine at one replica and one worker; move to
    # Redis before scaling out. The per-account cooldown is in the database.
    ip = request.client.host if request.client else ""
    now = time.time()
    if len(_reset_attempts) > 10_000:
        _reset_attempts.clear()
    recent = [t for t in _reset_attempts.get(ip, []) if t > now - _RESET_WINDOW_SECONDS]
    recent.append(now)
    _reset_attempts[ip] = recent[-(_RESET_MAX_PER_WINDOW + 1) :]
    if len(recent) > _RESET_MAX_PER_WINDOW:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many attempts. Please try again in a few minutes.",
        )


def _require_password_reset(request: Request) -> None:
    if not password_reset_enabled(request.app.state.config):
        raise HTTPException(400, detail="Password reset is not available.")
    _limit_reset_attempts(request)


class ForgotPasswordForm(BaseModel):
    email: str


class ResetPasswordForm(BaseModel):
    token: str
    password: str


def _send_password_reset(config, email: str) -> None:
    user = Users.get_user_by_email(email)
    if not user:
        return
    issued = PasswordResets.issue(user.id)
    if not issued:
        return
    ok, err = deliver_password_reset_email(config, user.email, issued[0])
    if not ok:
        log.warning("Password reset email to user %s failed: %s", user.id, err)


def _send_password_changed(config, user) -> None:
    ok, err = deliver_password_changed_email(config, user.email)
    if not ok:
        log.warning("Password changed email to user %s failed: %s", user.id, err)


@router.post("/password/forgot", response_model=bool)
def forgot_password(
    request: Request, form_data: ForgotPasswordForm, background_tasks: BackgroundTasks
):
    _require_password_reset(request)
    # Everything after this runs after the response, so the reply and its
    # timing are the same whether or not the account exists.
    background_tasks.add_task(
        _send_password_reset,
        request.app.state.config,
        (form_data.email or "").strip().lower(),
    )
    return True


@router.post("/password/reset", response_model=bool)
def reset_password(
    request: Request, form_data: ResetPasswordForm, background_tasks: BackgroundTasks
):
    _require_password_reset(request)
    if not form_data.password:
        raise HTTPException(400, detail="Enter a new password.")
    if len(form_data.password.encode("utf-8")) > 72:
        raise HTTPException(400, detail=ERROR_MESSAGES.PASSWORD_TOO_LONG)

    user_id = PasswordResets.consume(form_data.token)
    user = Users.get_user_by_id(user_id) if user_id else None
    if not user:
        raise HTTPException(
            400,
            detail="This link has expired or was already used. Ask for a new one.",
        )
    if not Auths.update_user_password_by_id(
        user.id, get_password_hash(form_data.password)
    ):
        raise HTTPException(400, detail=ERROR_MESSAGES.DEFAULT())
    Users.end_sessions_by_id(user.id)
    background_tasks.add_task(_send_password_changed, request.app.state.config, user)
    return True


@router.post("/signout/all", response_model=bool)
def signout_all(user=Depends(get_current_user)):
    # Every token issued so far stops working, this browser's included.
    return Users.end_sessions_by_id(user.id) is not None


@router.get("/signout")
async def signout(request: Request, response: Response):
    cookie_kwargs = {
        "httponly": True,
        "samesite": WEBUI_AUTH_COOKIE_SAME_SITE,
        "secure": WEBUI_AUTH_COOKIE_SECURE,
    }
    response.delete_cookie("token", **cookie_kwargs)
    response.delete_cookie("oauth_id_token", **cookie_kwargs)

    # Google (and other non-OIDC) OAuth sets oauth_id_token when signup is
    # enabled, but OPENID_PROVIDER_URL is empty. Fetching that URL used to
    # 500 and abort signout before the session cookies were cleared.
    openid_provider_url = (OPENID_PROVIDER_URL.value or "").strip()
    oauth_id_token = request.cookies.get("oauth_id_token")
    if ENABLE_OAUTH_SIGNUP.value and oauth_id_token and openid_provider_url:
        try:
            async with ClientSession() as session:
                async with session.get(openid_provider_url) as resp:
                    if resp.status == 200:
                        openid_data = await resp.json()
                        logout_url = openid_data.get("end_session_endpoint")
                        if logout_url:
                            return RedirectResponse(
                                headers=response.headers,
                                url=f"{logout_url}?id_token_hint={oauth_id_token}",
                            )
                    else:
                        log.warning(
                            "OpenID configuration fetch failed with status %s; "
                            "continuing with local signout",
                            resp.status,
                        )
        except Exception as e:
            log.error("OpenID signout error: %s; continuing with local signout", e)

    return {"status": True}


############################
# AddUser
############################


@router.post("/add", response_model=SigninResponse)
async def add_user(form_data: AddUserForm, user=Depends(get_admin_user)):
    if not validate_email_format(form_data.email.lower()):
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, detail=ERROR_MESSAGES.INVALID_EMAIL_FORMAT
        )

    if Users.get_user_by_email(form_data.email.lower()):
        raise HTTPException(400, detail=ERROR_MESSAGES.EMAIL_TAKEN)

    validate_new_password(form_data.password)
    try:
        hashed = get_password_hash(form_data.password)
        role = "user" if form_data.role == "admin" else form_data.role
        user = Auths.insert_new_auth(
            form_data.email.lower(),
            hashed,
            form_data.name,
            form_data.profile_image_url,
            role,
        )

        if user:
            token = create_token(data={"id": user.id})
            return {
                "token": token,
                "token_type": "Bearer",
                "id": user.id,
                "email": user.email,
                "name": user.name,
                "role": user.role,
                "profile_image_url": user.profile_image_url,
            }
        else:
            raise HTTPException(500, detail=ERROR_MESSAGES.CREATE_USER_ERROR)
    except Exception as err:
        log.error(f"Add user error: {str(err)}")
        raise HTTPException(
            500, detail="An internal error occurred while adding the user."
        )


############################
# GetAdminDetails
############################


@router.get("/admin/details")
async def get_admin_details(request: Request, user=Depends(get_current_user)):
    if request.app.state.config.SHOW_ADMIN_DETAILS:
        admin_email = request.app.state.config.ADMIN_EMAIL
        admin_name = None

        log.info(f"Admin details - Email: {admin_email}, Name: {admin_name}")

        if admin_email:
            admin = Users.get_user_by_email(admin_email)
            if admin:
                admin_name = admin.name
        else:
            admin = Users.get_first_user()
            if admin:
                admin_email = admin.email
                admin_name = admin.name

        return {
            "name": admin_name,
            "email": admin_email,
        }
    else:
        raise HTTPException(400, detail=ERROR_MESSAGES.ACTION_PROHIBITED)


############################
# ToggleSignUp
############################


def _oauth_allowed_domains_csv(value) -> str:
    if isinstance(value, str):
        return value
    return ", ".join(str(domain).strip() for domain in (value or []) if str(domain).strip()) or "*"


def _parse_oauth_allowed_domains(value: str) -> list[str]:
    domains = [domain.strip() for domain in (value or "").split(",") if domain.strip()]
    return domains or ["*"]


@router.get("/admin/config")
async def get_admin_config(request: Request, user=Depends(get_admin_user)):
    return {
        "SHOW_ADMIN_DETAILS": request.app.state.config.SHOW_ADMIN_DETAILS,
        "WEBUI_URL": request.app.state.config.WEBUI_URL,
        "ENABLE_SIGNUP": request.app.state.config.ENABLE_SIGNUP,
        "ENABLE_API_KEY": request.app.state.config.ENABLE_API_KEY,
        "ENABLE_API_KEY_ENDPOINT_RESTRICTIONS": request.app.state.config.ENABLE_API_KEY_ENDPOINT_RESTRICTIONS,
        "API_KEY_ALLOWED_ENDPOINTS": request.app.state.config.API_KEY_ALLOWED_ENDPOINTS,
        "DEFAULT_USER_ROLE": request.app.state.config.DEFAULT_USER_ROLE,
        "JWT_EXPIRES_IN": request.app.state.config.JWT_EXPIRES_IN,
        "ENABLE_COMMUNITY_SHARING": request.app.state.config.ENABLE_COMMUNITY_SHARING,
        "ENABLE_MESSAGE_RATING": request.app.state.config.ENABLE_MESSAGE_RATING,
        "ENABLE_CHANNELS": request.app.state.config.ENABLE_CHANNELS,
        "ENABLE_OAUTH_SIGNUP": request.app.state.config.ENABLE_OAUTH_SIGNUP,
        "OAUTH_MERGE_ACCOUNTS_BY_EMAIL": request.app.state.config.OAUTH_MERGE_ACCOUNTS_BY_EMAIL,
        "OAUTH_ALLOWED_DOMAINS": _oauth_allowed_domains_csv(
            request.app.state.config.OAUTH_ALLOWED_DOMAINS
        ),
    }


class AdminConfig(BaseModel):
    SHOW_ADMIN_DETAILS: bool
    WEBUI_URL: str
    ENABLE_SIGNUP: bool
    ENABLE_API_KEY: bool
    ENABLE_API_KEY_ENDPOINT_RESTRICTIONS: bool
    API_KEY_ALLOWED_ENDPOINTS: str
    DEFAULT_USER_ROLE: str
    JWT_EXPIRES_IN: str
    ENABLE_COMMUNITY_SHARING: bool
    ENABLE_MESSAGE_RATING: bool
    ENABLE_CHANNELS: bool
    ENABLE_OAUTH_SIGNUP: bool = False
    OAUTH_MERGE_ACCOUNTS_BY_EMAIL: bool = False
    OAUTH_ALLOWED_DOMAINS: str = "*"


@router.post("/admin/config")
async def update_admin_config(
    request: Request, form_data: AdminConfig, user=Depends(get_admin_user)
):
    request.app.state.config.SHOW_ADMIN_DETAILS = form_data.SHOW_ADMIN_DETAILS
    request.app.state.config.WEBUI_URL = form_data.WEBUI_URL
    request.app.state.config.ENABLE_SIGNUP = form_data.ENABLE_SIGNUP

    request.app.state.config.ENABLE_API_KEY = form_data.ENABLE_API_KEY
    request.app.state.config.ENABLE_API_KEY_ENDPOINT_RESTRICTIONS = (
        form_data.ENABLE_API_KEY_ENDPOINT_RESTRICTIONS
    )
    request.app.state.config.API_KEY_ALLOWED_ENDPOINTS = (
        form_data.API_KEY_ALLOWED_ENDPOINTS
    )

    request.app.state.config.ENABLE_CHANNELS = form_data.ENABLE_CHANNELS

    if form_data.DEFAULT_USER_ROLE in ["pending", "user"]:
        request.app.state.config.DEFAULT_USER_ROLE = form_data.DEFAULT_USER_ROLE

    pattern = r"^(-1|0|(-?\d+(\.\d+)?)(ms|s|m|h|d|w))$"

    # Check if the input string matches the pattern
    if re.match(pattern, form_data.JWT_EXPIRES_IN):
        request.app.state.config.JWT_EXPIRES_IN = form_data.JWT_EXPIRES_IN

    request.app.state.config.ENABLE_COMMUNITY_SHARING = (
        form_data.ENABLE_COMMUNITY_SHARING
    )
    request.app.state.config.ENABLE_MESSAGE_RATING = form_data.ENABLE_MESSAGE_RATING

    request.app.state.config.ENABLE_OAUTH_SIGNUP = form_data.ENABLE_OAUTH_SIGNUP
    request.app.state.config.OAUTH_MERGE_ACCOUNTS_BY_EMAIL = (
        form_data.OAUTH_MERGE_ACCOUNTS_BY_EMAIL
    )
    request.app.state.config.OAUTH_ALLOWED_DOMAINS = _parse_oauth_allowed_domains(
        form_data.OAUTH_ALLOWED_DOMAINS
    )

    return {
        "SHOW_ADMIN_DETAILS": request.app.state.config.SHOW_ADMIN_DETAILS,
        "WEBUI_URL": request.app.state.config.WEBUI_URL,
        "ENABLE_SIGNUP": request.app.state.config.ENABLE_SIGNUP,
        "ENABLE_API_KEY": request.app.state.config.ENABLE_API_KEY,
        "ENABLE_API_KEY_ENDPOINT_RESTRICTIONS": request.app.state.config.ENABLE_API_KEY_ENDPOINT_RESTRICTIONS,
        "API_KEY_ALLOWED_ENDPOINTS": request.app.state.config.API_KEY_ALLOWED_ENDPOINTS,
        "ENABLE_CHANNELS": request.app.state.config.ENABLE_CHANNELS,
        "DEFAULT_USER_ROLE": request.app.state.config.DEFAULT_USER_ROLE,
        "JWT_EXPIRES_IN": request.app.state.config.JWT_EXPIRES_IN,
        "ENABLE_COMMUNITY_SHARING": request.app.state.config.ENABLE_COMMUNITY_SHARING,
        "ENABLE_MESSAGE_RATING": request.app.state.config.ENABLE_MESSAGE_RATING,
        "ENABLE_OAUTH_SIGNUP": request.app.state.config.ENABLE_OAUTH_SIGNUP,
        "OAUTH_MERGE_ACCOUNTS_BY_EMAIL": request.app.state.config.OAUTH_MERGE_ACCOUNTS_BY_EMAIL,
        "OAUTH_ALLOWED_DOMAINS": _oauth_allowed_domains_csv(
            request.app.state.config.OAUTH_ALLOWED_DOMAINS
        ),
    }


class LdapServerConfig(BaseModel):
    label: str
    host: str
    port: Optional[int] = None
    attribute_for_mail: str = "mail"
    attribute_for_username: str = "uid"
    app_dn: str
    app_dn_password: str
    search_base: str
    search_filters: str = ""
    use_tls: bool = True
    certificate_path: Optional[str] = None
    ciphers: Optional[str] = "ALL"


@router.get("/admin/config/ldap/server", response_model=LdapServerConfig)
async def get_ldap_server(request: Request, user=Depends(get_admin_user)):
    return {
        "label": request.app.state.config.LDAP_SERVER_LABEL,
        "host": request.app.state.config.LDAP_SERVER_HOST,
        "port": request.app.state.config.LDAP_SERVER_PORT,
        "attribute_for_mail": request.app.state.config.LDAP_ATTRIBUTE_FOR_MAIL,
        "attribute_for_username": request.app.state.config.LDAP_ATTRIBUTE_FOR_USERNAME,
        "app_dn": request.app.state.config.LDAP_APP_DN,
        "app_dn_password": request.app.state.config.LDAP_APP_PASSWORD,
        "search_base": request.app.state.config.LDAP_SEARCH_BASE,
        "search_filters": request.app.state.config.LDAP_SEARCH_FILTERS,
        "use_tls": request.app.state.config.LDAP_USE_TLS,
        "certificate_path": request.app.state.config.LDAP_CA_CERT_FILE,
        "ciphers": request.app.state.config.LDAP_CIPHERS,
    }


@router.post("/admin/config/ldap/server")
async def update_ldap_server(
    request: Request, form_data: LdapServerConfig, user=Depends(get_admin_user)
):
    required_fields = [
        "label",
        "host",
        "attribute_for_mail",
        "attribute_for_username",
        "app_dn",
        "app_dn_password",
        "search_base",
    ]
    for key in required_fields:
        value = getattr(form_data, key)
        if not value:
            raise HTTPException(400, detail=f"Required field {key} is empty")

    request.app.state.config.LDAP_SERVER_LABEL = form_data.label
    request.app.state.config.LDAP_SERVER_HOST = form_data.host
    request.app.state.config.LDAP_SERVER_PORT = form_data.port
    request.app.state.config.LDAP_ATTRIBUTE_FOR_MAIL = form_data.attribute_for_mail
    request.app.state.config.LDAP_ATTRIBUTE_FOR_USERNAME = (
        form_data.attribute_for_username
    )
    request.app.state.config.LDAP_APP_DN = form_data.app_dn
    request.app.state.config.LDAP_APP_PASSWORD = form_data.app_dn_password
    request.app.state.config.LDAP_SEARCH_BASE = form_data.search_base
    request.app.state.config.LDAP_SEARCH_FILTERS = form_data.search_filters
    request.app.state.config.LDAP_USE_TLS = form_data.use_tls
    request.app.state.config.LDAP_CA_CERT_FILE = form_data.certificate_path
    request.app.state.config.LDAP_CIPHERS = form_data.ciphers

    return {
        "label": request.app.state.config.LDAP_SERVER_LABEL,
        "host": request.app.state.config.LDAP_SERVER_HOST,
        "port": request.app.state.config.LDAP_SERVER_PORT,
        "attribute_for_mail": request.app.state.config.LDAP_ATTRIBUTE_FOR_MAIL,
        "attribute_for_username": request.app.state.config.LDAP_ATTRIBUTE_FOR_USERNAME,
        "app_dn": request.app.state.config.LDAP_APP_DN,
        "app_dn_password": request.app.state.config.LDAP_APP_PASSWORD,
        "search_base": request.app.state.config.LDAP_SEARCH_BASE,
        "search_filters": request.app.state.config.LDAP_SEARCH_FILTERS,
        "use_tls": request.app.state.config.LDAP_USE_TLS,
        "certificate_path": request.app.state.config.LDAP_CA_CERT_FILE,
        "ciphers": request.app.state.config.LDAP_CIPHERS,
    }


@router.get("/admin/config/ldap")
async def get_ldap_config(request: Request, user=Depends(get_admin_user)):
    return {"ENABLE_LDAP": request.app.state.config.ENABLE_LDAP}


class LdapConfigForm(BaseModel):
    enable_ldap: Optional[bool] = None


@router.post("/admin/config/ldap")
async def update_ldap_config(
    request: Request, form_data: LdapConfigForm, user=Depends(get_admin_user)
):
    request.app.state.config.ENABLE_LDAP = form_data.enable_ldap
    return {"ENABLE_LDAP": request.app.state.config.ENABLE_LDAP}


############################
# API Key
############################


class ApiKeyForm(BaseModel):
    name: str = Field(max_length=100)
    scopes: list[str]
    expires_in_days: int = Field(ge=1, le=MAX_TTL_DAYS)


class CreatedApiKey(ApiKeyModel):
    key: str


@router.get("/api_keys", response_model=list[ApiKeyModel])
async def list_api_keys(user=Depends(get_signed_in_user)):
    return ApiKeys.list_by_user(user.id)


@router.post("/api_keys", response_model=CreatedApiKey)
async def create_api_key(
    request: Request, form_data: ApiKeyForm, user=Depends(get_signed_in_user)
):
    """The response holds the key itself, which is never shown again."""
    if not request.app.state.config.ENABLE_API_KEY:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            detail=ERROR_MESSAGES.API_KEY_CREATION_NOT_ALLOWED,
        )
    name = form_data.name.strip()
    scopes = sorted(set(form_data.scopes))
    if not name:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="Give the key a name.")
    if not scopes or not set(scopes) <= SCOPES:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            detail=f"Choose scopes from: {', '.join(sorted(SCOPES))}.",
        )
    if SCOPE_FULL in scopes:
        scopes = [SCOPE_FULL]
    from open_webui.utils.organizations import is_platform_admin

    if set(scopes) & ADMIN_ONLY_SCOPES and not is_platform_admin(user.id):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            detail="Only admins can give a key access to users or admin settings.",
        )
    key, secret = ApiKeys.create(user.id, name, scopes, form_data.expires_in_days)
    return CreatedApiKey(**key.model_dump(), key=secret)


@router.delete("/api_keys/{key_id}", response_model=bool)
async def delete_api_key(key_id: str, user=Depends(get_signed_in_user)):
    if not ApiKeys.delete(key_id, user_id=user.id):
        raise HTTPException(404, detail="Sorry, we couldn't find that API key.")
    return True
