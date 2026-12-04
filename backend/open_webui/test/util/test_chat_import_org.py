"""A chat can be imported only into an organization the caller belongs to."""

import asyncio
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

from open_webui.models.chats import ChatImportForm
from open_webui.routers import chats as chats_router


def _import(form, member):
    chats = MagicMock()
    with (
        patch.object(chats_router, "is_member", return_value=member),
        patch.object(chats_router, "Chats", chats),
    ):
        try:
            asyncio.run(
                chats_router.import_chat(form, user=MagicMock(id="u1"), organization_id="u1")
            )
        except HTTPException as e:
            return chats, e.status_code
    return chats, None


def test_import_into_another_organization_is_refused():
    form = ChatImportForm(chat={}, organization_id="other-org", visibility="organization")
    chats, code = _import(form, member=False)
    assert code == 403
    chats.import_chat.assert_not_called()


def test_import_into_own_personal_organization_is_private():
    form = ChatImportForm(chat={}, organization_id="u1", visibility="organization")
    with patch.object(chats_router, "resolve_visibility", return_value="private") as resolve:
        chats, code = _import(form, member=True)
    resolve.assert_called_once_with("u1", "organization")
    assert form.visibility == "private"
    chats.import_chat.assert_called_once()
