"""Send skills on demand: the model reads a skill's instructions with
``read_skill`` and runs it with ``run_skill``.

Both tools are fixed for the chat, so the tool list never changes and the
prompt cache is kept; a skill's instructions arrive as a tool result at the end
of the conversation. Skills stay in the chat's tools for execution.
"""

import difflib
import json
import re
import shlex
from functools import partial

READ_SKILL = "read_skill"
RUN_SKILL = "run_skill"
# The usage block the app copies from SKILL.md into a skill's description (utils/skills.py).
USAGE_BLOCK = re.compile(r"Usage / CLI flags[^\n]*\n\s*```[^\n]*\n(.*?)```", re.DOTALL)
USAGE_LINE = re.compile(r"uv run \$\{CLAUDE_SKILL_DIR\}/scripts/\S+\.py ?([^\n]*)")

READ_SKILL_SPEC = {
    "name": READ_SKILL,
    "description": (
        "Read skills' full instructions when their usage is not enough. Every skill this chat has "
        "is listed in the system prompt; name all the skills you need in one call."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "names": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Skill names, e.g. ['imerg_fetch', 'plot']",
            }
        },
        "required": ["names"],
    },
}


def _argv(value):
    """argv sent as one string, JSON or shell-style, as a list."""
    if not isinstance(value, str):
        return value
    try:
        parsed = json.loads(value)
    except ValueError:
        return shlex.split(value)
    return parsed if isinstance(parsed, list) else shlex.split(value)


def _builtin(fn, spec: dict) -> dict:
    return {
        "toolkit_id": "builtin",
        "callable": fn,
        "spec": spec,
        "pydantic_model": None,
        "file_handler": False,
        "citation": False,
    }


def add_skill_tools(tools_dict: dict, messages: list[dict] = ()) -> set[str]:
    """Add ``read_skill`` and ``run_skill``; return the skills they serve."""
    # Only skills share one schema; tool servers and workspace tools keep their own.
    skills = {name for name, tool in tools_dict.items() if tool.get("kind") == "skill"}
    if not skills:
        return skills

    def unknown(name: str) -> str:
        close = difflib.get_close_matches(name or "", sorted(skills), n=3)
        hint = f" Did you mean {', '.join(close)}?" if close else ""
        return f"No skill `{name}` in this chat.{hint} Skills it has are listed in the system prompt."

    # Skills whose instructions earlier tool results hold, as plain or JSON-escaped text.
    seen = "\n".join(str(m.get("content")) for m in messages if m.get("role") == "tool")
    explained = {s for s in skills if f"## {s}\n" in seen or f"## {s}\\n" in seen}
    callables = {s: tools_dict[s]["callable"] for s in skills}

    def instructions(name: str) -> str:
        return f"## {name}\n{(tools_dict[name]['spec'].get('description') or '').strip()}"

    async def read_skill(names: list[str] = [], **_ignored) -> str:
        names = [names] if isinstance(names, str) else names or [""]
        explained.update(names)
        return "\n\n".join(instructions(name) if name in skills else unknown(name) for name in names)

    async def run_skill(skill: str = "", **kwargs):
        if skill not in skills:
            return unknown(skill)
        if "argv" in kwargs:
            kwargs["argv"] = _argv(kwargs["argv"])
        result = await callables[skill](**kwargs)
        # The first usage error from a skill the model never read: send its instructions.
        if skill not in explained and isinstance(result, dict) and str(result.get("stderr")).startswith("usage:"):
            explained.add(skill)
            result = {**result, "instructions": instructions(skill)}
        return result

    # A skill called by its own name, though not sent as a tool, runs as run_skill runs it.
    # Without argv its arguments were guessed and dropped, so say how to call it instead.
    async def by_name(name: str, **kwargs):
        if "argv" in kwargs:
            return await run_skill(name, **kwargs)
        explained.add(name)
        return f'Run `{name}` with run_skill(skill="{name}", argv=[...]).\n\n{instructions(name)}'

    for name in skills:
        tools_dict[name] = {**tools_dict[name], "callable": partial(by_name, name)}

    # Every skill takes the same arguments; run_skill adds which skill to run.
    params = tools_dict[min(skills)]["spec"].get("parameters") or {}
    run_spec = {
        "name": RUN_SKILL,
        "description": "Run a skill; argv follows its usage. Read its instructions with read_skill only when the usage is not enough.",
        "parameters": {
            **params,
            "properties": {
                "skill": {"type": "string", "enum": sorted(skills), "description": "Skill name, e.g. 'plot'"},
                **(params.get("properties") or {}),
            },
            "required": ["skill", *(params.get("required") or [])],
        },
    }
    tools_dict[READ_SKILL] = _builtin(read_skill, READ_SKILL_SPEC)
    tools_dict[RUN_SKILL] = _builtin(run_skill, run_spec)
    return skills


def usage(name: str, tool: dict) -> str:
    """Each way to run a skill, from its usage block, as `name <flags>`."""
    block = USAGE_BLOCK.search((tool.get("spec") or {}).get("description") or "")
    lines = USAGE_LINE.findall(block.group(1)) if block else []
    return "".join(f" `{f'{name} {flags.strip()}'.strip()}`" for flags in lines)


def call_name(name: str, params: dict) -> str:
    """A ``run_skill`` call goes by its skill's name (``depends_on``, traces)."""
    return params.get("skill") or name if name == RUN_SKILL else name
