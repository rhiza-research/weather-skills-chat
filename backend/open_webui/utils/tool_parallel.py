"""Schedule same-turn tool calls: parallel by default, serial via depends_on."""

from __future__ import annotations

import os
import re
from typing import Any, Iterable

DEPENDS_ON_PARAM = "depends_on"
DISPLAY_PARAM = "display"
ACTIVITY_PARAM = "activity"

# These parameters are added to every tool, so every model call carries one copy per
# tool. Their descriptions stay short; TOOL_CALL_GUIDANCE explains them once in the
# system prompt.
DEPENDS_ON_SCHEMA = {
    "type": "array",
    "items": {"type": "string"},
    "description": "Optional. Calls in this turn that must finish first.",
}


DISPLAY_SCHEMA = {
    "type": "string",
    "description": "Optional. Short phrase shown to the user while this call runs.",
}

ACTIVITY_SCHEMA = {
    "type": "string",
    "description": "Optional. Short phrase for this turn's whole batch of calls.",
}

TOOL_CALL_GUIDANCE = (
    "Tool calls in the same turn start at the same moment, regardless of the order "
    "you list them. Before sending several calls together, check each call's input "
    "paths: if any of them is the `-o` output of another call in the same turn, that "
    "call must set `depends_on` to the writer's tool_call id, or go in a later turn. "
    "This applies to every reader, including inspect_zarr, verify, concat and plot. "
    "Two calls must never write the same `-o` path in one turn. Omit `depends_on` "
    "only for calls that read files that already existed before this turn.\n\n"
    "When you call a tool, set its optional `display` argument to a short phrase the "
    "user will see instead of the function name while the call runs, such as "
    '"Checking the most recent available date for IMERG" or "Grouping the data into '
    'weekly bins". Omit `display` to show the function name. When you call several '
    "tools in one turn, also set optional `activity` on one of those calls to a short "
    'phrase for the whole batch, such as "Fetching IMERG and clipping to Kenya"; '
    "each call should still set `display`."
)

# These tools read files other same-turn calls may still be writing.
SERIAL_AFTER_SIBLINGS = frozenset({"display_image", "read_artifact"})


def _ensure_parameter_properties(spec: dict | None) -> dict:
    spec = spec if isinstance(spec, dict) else {}
    params = spec.setdefault("parameters", {})
    if not isinstance(params, dict):
        spec["parameters"] = params = {"type": "object", "properties": {}}
    props = params.setdefault("properties", {})
    if not isinstance(props, dict):
        params["properties"] = props = {}
    return props


def inject_depends_on_spec(spec: dict | None) -> dict:
    """Add reserved depends_on, display, and activity parameters to a function spec."""
    spec = spec if isinstance(spec, dict) else {}
    props = _ensure_parameter_properties(spec)
    props.setdefault(DEPENDS_ON_PARAM, dict(DEPENDS_ON_SCHEMA))
    props.setdefault(DISPLAY_PARAM, dict(DISPLAY_SCHEMA))
    props.setdefault(ACTIVITY_PARAM, dict(ACTIVITY_SCHEMA))
    return spec


def parse_depends_on(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    out = []
    for item in value:
        text = str(item).strip()
        if text and text not in out:
            out.append(text)
    return out


def strip_depends_on(params: dict | None) -> tuple[dict, list[str]]:
    cleaned = dict(params or {})
    deps = parse_depends_on(cleaned.pop(DEPENDS_ON_PARAM, None))
    return cleaned, deps


def strip_display(params: dict | None) -> dict:
    """Drop reserved display and activity phrases before a tool function runs."""
    cleaned = dict(params or {})
    cleaned.pop(DISPLAY_PARAM, None)
    cleaned.pop(ACTIVITY_PARAM, None)
    return cleaned


def with_implicit_depends_on(
    names: list[str], depends_on: list[list[str]]
) -> list[list[str]]:
    """Make file-readers wait for other same-turn tools.

    ``display_image`` and ``read_artifact`` need the file on disk. The
    model often omits ``depends_on``, so those calls would run in parallel
    with the skill that writes the file.
    """
    if len(names) != len(depends_on):
        raise ValueError("names and depends_on must be the same length")
    siblings = [name for name in names if name and name not in SERIAL_AFTER_SIBLINGS]
    out: list[list[str]] = []
    for i, name in enumerate(names):
        deps = list(depends_on[i])
        if name in SERIAL_AFTER_SIBLINGS:
            for sib in siblings:
                if sib not in deps:
                    deps.append(sib)
        out.append(deps)
    return out


# Characters that separate a path from the rest of an argument, as in
# ``--input=PATH``, ``KIND:PATH=NAME`` or ``a.zarr,b.zarr``.
_PATH_SEPARATORS = re.compile(r"[=:,]")


def _argv_list(params: Any) -> list:
    argv = params.get("argv") if isinstance(params, dict) else None
    return argv if isinstance(argv, list) else []


def _argv_tokens(params: Any) -> list[str]:
    """Skill argv with ``--flag=value`` split in two and paths normalized."""
    return [
        os.path.normpath(t)
        for a in _argv_list(params)
        for t in str(a).split("=", 1)
        if t
    ]


def _read_paths(params: Any) -> set[str]:
    """Every path an argv may read: each argument whole and each piece between separators.

    A path still has to match a sibling's output exactly, so ``a.zarr`` does not
    match ``data.zarr``. A piece that is not a path can only add a wait.
    """
    pieces = {
        p for a in _argv_list(params) for p in _PATH_SEPARATORS.split(str(a)) if p
    }
    return set(_argv_tokens(params)) | {os.path.normpath(p) for p in pieces}


def with_path_depends_on(
    call_ids: list[str], params: list[Any], depends_on: list[list[str]]
) -> list[list[str]]:
    """Make a call wait for siblings whose ``-o`` output is in its argv.

    The model often omits ``depends_on`` for a call that reads another call's
    output. Two calls writing the same path run in issue order.
    """
    tokens = [_argv_tokens(p) for p in params]
    writes = [{b for a, b in zip(t, t[1:]) if a in ("-o", "--output")} for t in tokens]
    out: list[list[str]] = []
    for i, deps in enumerate(depends_on):
        deps = list(deps)
        reads = _read_paths(params[i]) - writes[i]
        for j, call_id in enumerate(call_ids):
            if j != i and call_id not in deps:
                if writes[j] & reads or (j < i and writes[j] & writes[i]):
                    deps.append(call_id)
        out.append(deps)
    return out


def execution_waves(
    call_ids: list[str],
    names: list[str],
    depends_on: list[list[str]],
) -> list[list[int]]:
    """Partition same-turn calls into waves.

    A call may depend on sibling tool_call ids or function names. A name means
    the calls with that name issued before this one, or every call with that
    name when none comes earlier. So in fetch → select → label_group(depends_on
    select) → select, label_group waits only for the first select. Dependencies
    that are not in this batch are treated as already satisfied (prior turn).
    Cycles fall back to running the remaining calls one at a time, in order.
    """
    n = len(call_ids)
    if n == 0:
        return []
    if n != len(names) or n != len(depends_on):
        raise ValueError("call_ids, names, and depends_on must be the same length")

    id_to_idx = {cid: i for i, cid in enumerate(call_ids) if cid}
    name_to_idxs: dict[str, list[int]] = {}
    for i, name in enumerate(names):
        if name:
            name_to_idxs.setdefault(name, []).append(i)

    pred: list[set[int]] = [set() for _ in range(n)]
    for i, deps in enumerate(depends_on):
        for dep in deps:
            if dep in id_to_idx:
                j = id_to_idx[dep]
                if j != i:
                    pred[i].add(j)
                continue
            matches = [j for j in name_to_idxs.get(dep, []) if j != i]
            earlier = [j for j in matches if j < i]
            pred[i].update(earlier or matches)

    remaining = set(range(n))
    completed: set[int] = set()
    waves: list[list[int]] = []

    while remaining:
        wave = sorted(i for i in remaining if pred[i].issubset(completed))
        if not wave:
            # Cycle — run the rest one at a time in issue order, so a chain
            # still sees each earlier call's output.
            waves.extend([i] for i in sorted(remaining))
            break
        waves.append(wave)
        remaining.difference_update(wave)
        completed.update(wave)

    return waves
