"""Provider calls go through the metered route, and org-level actions need the right role."""

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

from open_webui import tasks
from open_webui.models.secrets import SecretUpdateForm
from open_webui.routers import invitations, openai, secrets


def test_no_provider_route_takes_a_chat_or_a_free_path():
    paths = {route.path for route in openai.router.routes}
    assert "/chat/completions" not in paths
    assert "/audio/speech" not in paths
    assert not [p for p in paths if "{path" in p]


def test_a_running_reply_is_found_by_its_chat():
    with patch.dict(tasks.chat_tasks, {"chat-a": ["t1", "t2"], "chat-b": ["t3"]}, clear=True):
        assert tasks.chat_id_for_task("t3") == "chat-b"
        assert tasks.chat_id_for_task("t1") == "chat-a"
        assert tasks.chat_id_for_task("unknown") is None


def _org_for_invite(active):
    org = SimpleNamespace(id="org-1", kind="workspace", active=active)
    with (
        patch.object(invitations.Organizations, "get_organization_by_id", return_value=org),
        patch.object(invitations, "is_at_least", return_value=True),
    ):
        return invitations._org_for_invite("org-1", SimpleNamespace(id="u1"))


def test_invitations_need_an_activated_organization():
    with pytest.raises(HTTPException) as refused:
        _org_for_invite(active=False)
    assert refused.value.status_code == 400
    assert _org_for_invite(active=True).id == "org-1"


def _update_secret(row_visibility, new_visibility, *, admin):
    row = SimpleNamespace(
        id="s1", name="API_KEY", visibility=row_visibility, organization_id="org-1"
    )
    store = MagicMock()
    store.get_by_id.return_value = row
    store.get_shared.return_value = None
    store.get_private.return_value = None
    store.update.return_value = SimpleNamespace(visibility=new_visibility or row_visibility)
    with (
        patch.object(secrets, "Secrets", store),
        patch.object(secrets, "can_manage_secret", return_value=True),
        patch.object(secrets, "is_personal_org", return_value=False),
        patch.object(secrets, "is_org_admin", return_value=admin),
    ):
        form = SecretUpdateForm(visibility=new_visibility)
        asyncio.run(secrets.update_secret("s1", form, user=SimpleNamespace(id="u1")))
    return store


def test_only_an_org_admin_makes_a_secret_an_organization_secret():
    with pytest.raises(HTTPException) as refused:
        _update_secret("private", "organization", admin=False)
    assert refused.value.status_code == 403
    store = _update_secret("private", "organization", admin=True)
    store.get_shared.assert_called_once_with("org-1", "API_KEY")
    store.update.assert_called_once()


def test_a_member_still_edits_their_own_private_secret():
    _update_secret("private", None, admin=False).update.assert_called_once()
