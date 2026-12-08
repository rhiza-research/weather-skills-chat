"""A stored chat as text a model can search and read in slices.

Pure functions over the chat's JSON, for the find_in_chat and read_chat tools.
"""

import html
import re
from datetime import datetime, timezone
from typing import Optional

from open_webui.utils.model_messages import _decode_attr_value

INLINE_IMAGE = re.compile(r"data:[a-z/+.-]+;base64,[A-Za-z0-9+/=]+")
# A tool call's arguments and result are stored as escaped JSON in its tag.
DETAILS_TAG = re.compile(r"<details\b[^>]*>")
ATTRIBUTE = re.compile(r'(\w+)="([^"]*)"')
# Matches in the same stretch of a message count as one place.
PLACE_CHARS = 2000


def message_text(message: dict) -> str:
    """A message as a reader sees it. Inline images are most of a chat's stored
    characters and hold no words, so each becomes a marker."""
    content = message.get("content")
    if not isinstance(content, str):
        return ""
    text = INLINE_IMAGE.sub("[image]", content)
    return DETAILS_TAG.sub(lambda tag: ATTRIBUTE.sub(_readable_attribute, tag[0]), text)


def _readable_attribute(match) -> str:
    value = _decode_attr_value(match[2])
    if not isinstance(value, str):
        value = html.unescape(match[2])
    return f'{match[1]}="{value}"'


def query_words(query: str) -> list[str]:
    return list(dict.fromkeys(re.findall(r"[^\W_]+", (query or "").lower())))


def thread(chat: dict, message_id: Optional[str] = None) -> list[dict]:
    """The messages, first to last, of the branch that holds message_id, or of
    the branch the chat shows when none is given."""
    history = chat.get("history") or {}
    messages = history.get("messages")
    if not isinstance(messages, dict):
        return []
    start = messages.get(message_id or history.get("currentId"))
    if start is None:
        return [] if message_id else list(messages.values())

    seen = set()
    chain = []
    node = start
    while node is not None and id(node) not in seen:
        seen.add(id(node))
        chain.append(node)
        node = messages.get(node.get("parentId"))
    chain.reverse()
    node = start
    while node.get("childrenIds"):
        node = messages.get(node["childrenIds"][-1])
        if node is None or id(node) in seen:
            break
        seen.add(id(node))
        chain.append(node)
    return chain


def find_places(chat: dict, query: str, limit: int = 10) -> list[dict]:
    """Where the query's words are in the chat, best place first.

    A word matches at the start of a word, as in the sidebar search. A place's
    score is how many times the words occur there, scaled by the share of the
    words it holds.
    """
    words = query_words(query)
    messages = (chat.get("history") or {}).get("messages")
    if not words or not isinstance(messages, dict):
        return []
    patterns = [
        re.compile(rf"(?<![^\W_]){re.escape(word)}", re.IGNORECASE) for word in words
    ]
    places = {}
    for message_id, message in messages.items():
        text = message_text(message)
        for index, pattern in enumerate(patterns):
            for match in pattern.finditer(text):
                place = places.setdefault(
                    (message_id, match.start() // PLACE_CHARS),
                    {"message": message, "text": text, "offset": match.start(), "counts": {}},
                )
                place["offset"] = min(place["offset"], match.start())
                place["counts"][index] = place["counts"].get(index, 0) + 1

    found = []
    for (message_id, _), place in places.items():
        counts = place["counts"]
        offset = place["offset"]
        found.append(
            {
                "message_id": message_id,
                "role": place["message"].get("role"),
                "time": _time(place["message"]),
                "offset": offset,
                "score": round(sum(counts.values()) * len(counts) / len(words), 2),
                "snippet": " ".join(
                    place["text"][max(0, offset - 80) : offset + 220].split()
                ),
            }
        )
    found.sort(key=lambda place: -place["score"])
    return found[:limit]


def read_slice(
    chat: dict,
    message_id: Optional[str] = None,
    offset: int = 0,
    before: int = 2000,
    after: int = 20000,
) -> Optional[str]:
    """Part of the chat's transcript around a place, or None when the chat has
    no such message.

    The place is `offset` characters into message_id's text, or the start of
    the chat. The slice ends with where it stopped, so a reader can go on.
    """
    messages = thread(chat, message_id)
    if not messages:
        return None
    blocks = []
    position = 0
    anchor = 0
    for number, message in enumerate(messages, 1):
        header = (
            f"\n--- message {number} of {len(messages)} | {message.get('role')}"
            f" | {_time(message)} | id {message.get('id')} ---\n"
        )
        text = message_text(message)
        if message_id and message.get("id") == message_id:
            anchor = position + len(header) + max(0, min(offset, len(text)))
        blocks.append((position, header, text, message))
        position += len(header) + len(text)
    transcript = "".join(header + text for _, header, text, _ in blocks)

    start = max(0, anchor - max(0, before))
    end = min(len(transcript), anchor + max(0, after))
    lines = []
    first = _block_at(blocks, start)
    if start > first[0] + len(first[1]):
        lines.append(
            f"[message id {first[3].get('id')} ({first[3].get('role')}),"
            f" from character {start - first[0] - len(first[1])}]"
        )
    lines.append(transcript[start:end])
    if end < len(transcript):
        last = _block_at(blocks, end)
        lines.append(
            f"\n[{len(transcript) - end} more characters. To go on: message_id"
            f" {last[3].get('id')}, offset {max(0, end - last[0] - len(last[1]))},"
            " before 0]"
        )
    else:
        lines.append("\n[end of chat]")
    if start > 0:
        lines.append(f"[{start} characters before this slice]")
    return "\n".join(lines)


def _block_at(blocks: list, position: int):
    return next(block for block in reversed(blocks) if block[0] <= position)


def _time(message: dict) -> str:
    try:
        stamp = datetime.fromtimestamp(float(message.get("timestamp")), timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return "time unknown"
    return stamp.strftime("%Y-%m-%d %H:%M UTC")
