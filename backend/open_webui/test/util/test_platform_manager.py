"""A platform manager manages users and organizations and cannot become an admin."""

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

from open_webui.models.organizations import (
    OrganizationMemberAddForm,
    OrganizationUpdateForm,
    PLATFORM_ORG_ID,
    _check_role,
)
from open_webui.models.users import UserModel, UserUpdateForm
from open_webui.routers import invitations, organizations, users
from open_webui.utils import organizations as org_utils

PLATFORM_ROLES = {"mgr": "manager", "adm": "admin", "mgr2": "manager"}
REQUEST = SimpleNamespace(headers={})
# The role a request carries: admin only for platform admins and owners.
MANAGER = SimpleNamespace(id="mgr", role="user")
ADMIN = SimpleNamespace(id="adm", role="admin")
WORKSPACE = SimpleNamespace(id="ws", kind="workspace", active=True)
PLATFORM = SimpleNamespace(id=PLATFORM_ORG_ID, kind="platform", active=True)


def _member(organization_id, user_id):
    role = PLATFORM_ROLES.get(user_id) if organization_id == PLATFORM_ORG_ID else None
    return SimpleNamespace(role=role) if role else None


@pytest.fixture(autouse=True)
def platform_members():
    with patch.object(type(org_utils.Organizations), "get_member", side_effect=_member):
        yield


def _forbidden(call):
    with pytest.raises(HTTPException) as raised:
        asyncio.run(call) if asyncio.iscoroutine(call) else call()
    assert raised.value.status_code == 403


def _person(user_id="u1"):
    return UserModel(
        id=user_id,
        name="Person",
        email="person@example.com",
        role="user",
        profile_image_url="/user.png",
        last_active_at=0,
        updated_at=0,
        created_at=0,
        api_key="sk-secret",
    )


def test_manager_role_exists_only_in_the_platform_organization():
    _check_role(PLATFORM, "manager")
    with pytest.raises(ValueError):
        _check_role(WORKSPACE, "manager")
    with pytest.raises(ValueError):
        _check_role(PLATFORM, "user")


def test_manager_is_not_a_platform_admin():
    assert org_utils.is_user_manager("mgr")
    assert not org_utils.is_platform_admin("mgr")
    assert org_utils.is_user_manager("adm")
    assert not org_utils.is_user_manager("u1")
    org_utils.require_platform_admin(MANAGER, REQUEST, manager=True)
    _forbidden(lambda: org_utils.require_platform_admin(MANAGER, REQUEST))


def test_manager_manages_members_everywhere_but_the_platform_organization():
    assert org_utils.manages_members("ws", "mgr")
    assert not org_utils.manages_members(PLATFORM_ORG_ID, "mgr")
    assert org_utils.manages_members(PLATFORM_ORG_ID, "adm")


def test_manager_cannot_add_platform_members():
    form = OrganizationMemberAddForm(user_id="mgr", role="admin")
    with patch.object(
        type(organizations.Organizations), "get_organization_by_id", return_value=PLATFORM
    ):
        _forbidden(organizations.add_organization_member(PLATFORM_ORG_ID, form, MANAGER))


def test_manager_adds_an_organization_admin():
    form = OrganizationMemberAddForm(user_id="u1", role="admin")
    with (
        patch.object(
            type(organizations.Organizations), "get_organization_by_id", return_value=WORKSPACE
        ),
        patch.object(type(organizations.Organizations), "add_member") as add,
        patch.object(organizations, "Users", MagicMock()),
        patch.object(organizations, "_with_members", lambda org, _id: org),
    ):
        asyncio.run(organizations.add_organization_member("ws", form, MANAGER))
    add.assert_called_once_with("ws", "u1", "admin")


def _update(org, user, **fields):
    with (
        patch.object(
            type(organizations.Organizations), "get_organization_by_id", return_value=org
        ),
        patch.object(
            type(organizations.Organizations), "update_organization", return_value=org
        ) as update,
        patch.object(organizations, "_with_members", lambda org, _id: org),
    ):
        asyncio.run(
            organizations.update_organization(
                org.id, OrganizationUpdateForm(**fields), REQUEST, user
            )
        )
    return update


def test_manager_sets_limits_and_organization_switches():
    _update(WORKSPACE, MANAGER, monthly_limit_usd=50).assert_called_once()
    _update(WORKSPACE, MANAGER, can_use_large_runners=True).assert_called_once()
    _update(WORKSPACE, MANAGER, can_use_zarr_map=True).assert_called_once()
    _update(WORKSPACE, MANAGER, can_add_models=True).assert_called_once()


def test_manager_cannot_change_the_platform_organization():
    for fields in ({"monthly_limit_usd": 50}, {"can_add_models": True}, {"name": "Ours"}):
        with pytest.raises(HTTPException) as raised:
            _update(PLATFORM, MANAGER, **fields)
        assert raised.value.status_code == 403
    _update(PLATFORM, ADMIN, monthly_limit_usd=50).assert_called_once()


def _edit(session_user, target_id, password=None):
    target = _person(target_id)
    form = UserUpdateForm(
        name="Person",
        email="new@example.com",
        profile_image_url="/user.png",
        password=password,
    )
    table = MagicMock()
    table.get_user_by_id.return_value = target
    table.get_user_by_email.return_value = None
    table.update_user_by_id.return_value = target
    with (
        patch.object(users, "Users", table),
        patch.object(users, "Auths", MagicMock()),
        patch.object(users, "validate_new_password"),
        patch.object(users, "get_password_hash", return_value="hash"),
    ):
        return asyncio.run(users.update_user_by_id(target_id, form, session_user))


def test_manager_edits_an_email_without_seeing_the_api_key():
    assert _edit(MANAGER, "u1").api_key is None
    assert _edit(ADMIN, "u1", password="new-password-1").api_key == "sk-secret"


def test_manager_cannot_set_a_password_or_edit_platform_members():
    _forbidden(lambda: _edit(MANAGER, "u1", password="new-password-1"))
    _forbidden(lambda: _edit(MANAGER, "adm"))
    _forbidden(lambda: _edit(MANAGER, "mgr2"))


def test_user_list_hides_api_keys_from_a_manager():
    people = [_person("u1"), _person("u2")]
    with patch.object(users, "Users", MagicMock(get_users=lambda skip, limit: people)):
        listed = asyncio.run(users.get_users(user=MANAGER))
    assert [item.api_key for item in listed] == [None, None]


def test_only_an_admin_invites_an_admin():
    invitations._require_platform_admin(MANAGER)
    invitations._require_platform_admin(MANAGER, "user")
    invitations._require_platform_admin(ADMIN, "admin")
    _forbidden(lambda: invitations._require_platform_admin(MANAGER, "admin"))
