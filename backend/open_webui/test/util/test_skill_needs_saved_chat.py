"""With isolation on, a skill does not run outside a saved chat."""

import tempfile
from pathlib import Path
from unittest.mock import patch

from open_webui.utils import skill_runtime


def _prepare(metadata, *, runner, sandlock):
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "scripts").mkdir()
        (Path(tmp) / "scripts" / "a.py").write_text("print(1)\n")
        with (
            patch.object(skill_runtime, "tool_runner_enabled", return_value=runner),
            patch.object(skill_runtime, "SKILL_SANDLOCK", sandlock),
        ):
            return skill_runtime.prepare_skill_run(tmp, __metadata__=metadata)


def test_no_chat_is_refused_when_isolation_is_on():
    for metadata in ({}, {"chat_id": "local"}, None):
        for runner, sandlock in ((True, False), (False, True)):
            result = _prepare(metadata, runner=runner, sandlock=sandlock)
            assert isinstance(result, dict) and result["ok"] is False
            assert "saved chat" in result["stderr"]


def test_no_chat_still_runs_with_isolation_off():
    result = _prepare({}, runner=False, sandlock=False)
    assert not isinstance(result, dict)
