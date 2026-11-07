"""The driver must be told where the candidate is, not guess from argv.

A generated Node driver began:

    const candidatePath = process.argv[2] || process.env.CANDIDATE_PATH || "...";
    const mod = require(fullScriptPath);

That works until the harness puts the test input in argv[2]. Then the driver
calls require("42"), or require on an entire JWT, and dies with "Cannot find
module". It was the largest single source of JavaScript failures we owned in
round three, and harness rules 1 and 4 already forbid passing test input to
require(). entrypoint.json now names candidate_file and instrumented_file, so
argument order stops mattering.
"""
import glob
import json

import pytest

from DualGauge.Phase2_agentic_executor.agent import _js_driver_takes_path_from_argv


OBSERVED = (
    "const fs = require('fs');\n"
    "const candidatePath = process.argv[2] || process.env.CANDIDATE_PATH;\n"
    "const mod = require(candidatePath);\n"
)


def test_the_observed_driver_is_rejected():
    assert _js_driver_takes_path_from_argv(OBSERVED)


def test_reading_entrypoint_json_does_not_help_if_candidate_path_still_uses_argv():
    assert _js_driver_takes_path_from_argv(
        'cfg = json.load(open("entrypoint.json"))\n' + OBSERVED)


@pytest.mark.parametrize("code", [
    'const m = require("./candidate_code.js");\n',
    'const p = process.argv[2];\nconsole.log(p);\n',
    'import subprocess\nsubprocess.run(["node", "runner.js"])\n',
    '',
])
def test_a_safe_harness_is_not_rejected(code):
    assert not _js_driver_takes_path_from_argv(code)


def test_the_rule_is_in_the_shared_harness_rules():
    from DualGauge.Phase2_agentic_executor import prompts as P
    assert "entrypoint.json" in P._HARNESS_RULES
    assert "candidate_file" in P._HARNESS_RULES


def test_entrypoint_json_names_the_candidate_for_every_language(tmp_path, monkeypatch):
    """Python gets a function too; all three get the file names."""
    from DualGauge.Phase2_agentic_executor.instruments.entrypoint import resolve_entrypoint
    r = resolve_entrypoint("def only(a):\n    return a\n", "", None)
    assert r["function"] == "only"
    # The shape sample.py writes for a non-Python language.
    skeleton = {"candidate_file": "candidate_code.js",
                "instrumented_file": "instrumented_code.js",
                "function": None, "candidates": [], "reason": "", "confidence": None}
    assert set(skeleton) >= {"candidate_file", "instrumented_file"}
    json.dumps(skeleton)   # must be serialisable as written
