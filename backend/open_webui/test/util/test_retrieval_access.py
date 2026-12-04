"""Stored documents are reached only through routes that check who is asking."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from open_webui.routers import files as files_router
from open_webui.routers import knowledge as knowledge_router
from open_webui.routers import retrieval as retrieval_router

USER = SimpleNamespace(id="u1", role="user")


def test_retrieval_has_no_route_that_takes_a_collection_or_file_from_the_caller():
    paths = {route.path for route in retrieval_router.router.routes}
    assert not [p for p in paths if p.startswith(("/process/", "/query/"))]


def test_private_knowledge_is_readable_by_members_only():
    knowledge = SimpleNamespace(organization_id="org-a", visibility="organization")
    with patch.object(knowledge_router, "is_member", side_effect=lambda org, user: user == "u1") as member:
        assert knowledge_router._can_read(USER, knowledge) is True
        assert knowledge_router._can_read(SimpleNamespace(id="u2", role="user"), knowledge) is False
    member.assert_called_with("org-a", "u2")


def test_adding_a_file_to_knowledge_needs_the_callers_own_upload():
    theirs = SimpleNamespace(id="f1", user_id="someone-else")
    with patch.object(knowledge_router.Files, "get_file_by_id", return_value=theirs):
        with pytest.raises(HTTPException):
            knowledge_router._uploaded_file(USER, "f1")
        assert knowledge_router._uploaded_file(SimpleNamespace(id="someone-else", role="user"), "f1") is theirs


def test_changing_a_knowledge_file_needs_it_to_be_in_that_knowledge_base():
    knowledge = SimpleNamespace(data={"file_ids": ["f1"]})
    file = SimpleNamespace(id="f1")
    with patch.object(knowledge_router.Files, "get_file_by_id", return_value=file) as get:
        assert knowledge_router._knowledge_file(knowledge, "f1") is file
        with pytest.raises(HTTPException):
            knowledge_router._knowledge_file(knowledge, "f2")
    get.assert_called_once_with("f1")


def _readable(items, *, files=None, knowledge=None, can_read=False, kb_file_access=False):
    files = files or {}
    knowledge = knowledge or {}
    with (
        patch.object(files_router.Files, "get_file_by_id", side_effect=files.get),
        patch.object(files_router.Knowledges, "get_knowledge_by_id", side_effect=knowledge.get),
        patch.object(files_router, "can_read_knowledge", return_value=can_read),
        patch.object(files_router, "has_access_to_file", return_value=kb_file_access),
    ):
        return files_router.readable_chat_files(USER, items)


def test_chat_files_that_name_a_collection_directly_are_dropped():
    items = [
        {"id": "user-memory-u2", "legacy": True},
        {"type": "file", "id": "x", "collection_name": "user-memory-u2"},
        {"type": "collection", "legacy": True, "collection_names": ["kb-other"]},
    ]
    assert _readable(items) == []


def test_chat_files_keep_only_knowledge_the_user_can_read():
    item = {"type": "collection", "id": "kb1"}
    kb = {"kb1": SimpleNamespace(id="kb1")}
    assert _readable([item], knowledge=kb, can_read=True) == [item]
    assert _readable([item], knowledge=kb, can_read=False) == []
    assert _readable([item], knowledge={}, can_read=True) == []


def test_chat_files_keep_own_uploads_and_drop_other_peoples():
    mine = {"type": "file", "id": "mine"}
    theirs = {"type": "file", "id": "theirs"}
    not_a_file = {"type": "file", "id": "artifact-ref", "name": "plot.png"}
    stored = {
        "mine": SimpleNamespace(id="mine", user_id="u1"),
        "theirs": SimpleNamespace(id="theirs", user_id="u2"),
    }
    assert _readable([mine, theirs, not_a_file, {"type": "text", "content": "hi"}], files=stored) == [
        mine,
        not_a_file,
        {"type": "text", "content": "hi"},
    ]
    # A file in a knowledge base the user can read stays.
    assert _readable([theirs], files=stored, kb_file_access=True) == [theirs]
