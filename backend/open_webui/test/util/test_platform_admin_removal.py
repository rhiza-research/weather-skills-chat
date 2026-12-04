"""Removing someone from the platform organization also drops their stored admin role."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from open_webui.models import organizations as orgs
from open_webui.models.organizations import PLATFORM_ORG_ID, Organizations


def _remove(org_id, stored_role):
    users = MagicMock()
    users.get_user_by_id.return_value = SimpleNamespace(id="u1", role=stored_role)
    with (
        patch.object(orgs, "get_db", MagicMock()),
        patch.object(
            type(Organizations), "get_organization_by_id",
            return_value=SimpleNamespace(kind="platform"),
        ),
        patch.object(
            type(Organizations), "get_member", return_value=SimpleNamespace(role="admin")
        ),
        patch("open_webui.models.users.Users", users),
    ):
        assert Organizations.remove_member(org_id, "u1") is True
    return users


def test_platform_removal_demotes_a_stored_admin():
    _remove(PLATFORM_ORG_ID, "admin").update_user_role_by_id.assert_called_once_with("u1", "user")


def test_other_removals_leave_the_stored_role():
    _remove("some-org", "admin").update_user_role_by_id.assert_not_called()
    _remove(PLATFORM_ORG_ID, "user").update_user_role_by_id.assert_not_called()
