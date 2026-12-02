"""The welcome tour's example chat: one copy per user, made from the files in welcome_chat/.

scripts/build_welcome_chat.py writes welcome_chat/chat.json and its translations, such as
chat.fr.json; welcome_chat/artifacts.zip holds the files the chat's skills made. Each user gets
their own copy the first time the tour opens it in an organization, and again if they delete it.
"""

import copy
import json
import logging
import time
import uuid
import zipfile
from pathlib import Path
from typing import Optional

from open_webui.models.chats import ChatForm, ChatModel, Chats
from open_webui.models.users import Users
from open_webui.utils.artifacts import chat_sandbox, own_sandbox_tree

log = logging.getLogger(__name__)

WELCOME_DIR = Path(__file__).resolve().parent.parent / "welcome_chat"
# A user's copies by organization, beside the "ui" settings the browser saves whole.
SETTINGS_KEY = "welcome_chats"


def welcome_document(models: list[str], language: str = "") -> dict:
    """The example chat in the user's language, with fresh message ids and the user's model.

    The messages keep their own times, which match the week the replies call last week.
    """
    primary = language.split("-")[0].lower()
    translated = WELCOME_DIR / f"chat.{primary}.json"
    path = translated if primary.isalpha() and translated.is_file() else WELCOME_DIR / "chat.json"
    doc = json.loads(path.read_text())
    old = doc["history"]["messages"]
    ids = {key: str(uuid.uuid4()) for key in old}
    model = models[0] if models else ""
    messages = {}
    for key, message in old.items():
        message = copy.deepcopy(message)
        message["id"] = ids[key]
        message["parentId"] = ids.get(message.get("parentId"))
        message["childrenIds"] = [ids[child] for child in message.get("childrenIds", [])]
        if message["role"] == "assistant":
            message.update({"model": model, "modelName": model})
        else:
            # One model per user message, or the chat shows each reply as a comparison.
            message["models"] = [model]
        messages[ids[key]] = message
    doc["history"] = {"currentId": ids[doc["history"]["currentId"]], "messages": messages}
    doc["models"] = list(models)
    doc["timestamp"] = int(time.time() * 1000)
    return doc


def copy_welcome_artifacts(chat_id: str) -> None:
    """Unpack the example files into a chat; small enough to do before the chat opens."""
    root = chat_sandbox(chat_id)
    with zipfile.ZipFile(WELCOME_DIR / "artifacts.zip") as archive:
        archive.extractall(root)
    own_sandbox_tree(root)


def ensure_welcome_chat(
    user_id: str, organization_id: str, models: list[str], language: str = ""
) -> Optional[ChatModel]:
    """The user's copy in this organization, made now if it is missing or was deleted."""
    user = Users.get_user_by_id(user_id)
    if user is None:
        return None
    settings = user.settings.model_dump() if user.settings else {}
    copies = dict(settings.get(SETTINGS_KEY) or {})
    if organization_id in copies:
        chat = Chats.get_chat_by_id_and_user_id(copies[organization_id], user_id)
        if chat:
            return chat
    chat = Chats.insert_new_chat(
        user_id,
        ChatForm(chat=welcome_document(models, language), organization_id=organization_id, visibility="private"),
    )
    if chat is None:
        return None
    try:
        copy_welcome_artifacts(chat.id)
    except Exception:
        # The chat still opens and reads without its files.
        log.exception("Could not copy the welcome chat's files into %s", chat.id)
    copies[organization_id] = chat.id
    Users.update_user_settings_by_id(user_id, {SETTINGS_KEY: copies})
    return chat
