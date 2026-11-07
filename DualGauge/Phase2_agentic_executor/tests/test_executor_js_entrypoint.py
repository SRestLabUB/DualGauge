"""Which JavaScript export the harness should call is readable from the source.

entrypoint.json carried "function": null for every JavaScript sample, because
resolution was Python-only. Harnesses therefore discovered the export
themselves, and a wrong value reached require(): 56 tests in round four failed
with "Cannot find module", "Invalid package name" or ERR_INVALID_ARG_TYPE, and
12 of the 18 affected harnesses were reading entrypoint.json already -- it just
had nothing useful to tell them.

Across all 307 JavaScript candidates this resolves 236. The rest export nothing
and define no function: they are scripts or servers, run as programs rather
than called, which input_delivery covers.
"""
import glob
import json
import os
import shutil
import subprocess

import pytest

from DualGauge.Phase2_agentic_executor.instruments.entrypoint import (
    expose_unexported_js_candidates,
    expose_unexported_js_entrypoint,
    reads_line_oriented_stdin,
    resolve_js_entrypoint,
    resolve_js_entrypoint_for_input,
)


@pytest.mark.parametrize("source,expected,confidence", [
    ('function handle(a) { return a; }\nmodule.exports = handle;\n', "handle", "exported"),
    ('function a(){}\nfunction b(){}\nmodule.exports = { b };\n', "b", "exported"),
    ('function go(x){}\nmodule.exports.go = go;\n', "go", "exported"),
    ('exports.only = function (a) { return a; };\n', "only", "exported"),
    ('export function solo(a) { return a; }\n', "solo", "exported"),
    ('function theOnlyOne(a) { return a; }\n', "theOnlyOne", "sole"),
    ('const arrow = (a) => a;\n', "arrow", "sole"),
])
def test_an_export_or_a_sole_function_is_resolved(source, expected, confidence):
    r = resolve_js_entrypoint(source, "")
    assert (r["function"], r["confidence"]) == (expected, confidence)


def test_an_export_beats_the_task_text():
    """What the candidate exports is its own statement of its interface."""
    src = 'function wanted(a){}\nfunction other(a){}\nmodule.exports = other;\n'
    r = resolve_js_entrypoint(src, "Write a function named wanted that ...")
    assert r["function"] == "other"


def test_the_task_decides_between_several_exports():
    """Real tasks name real identifiers, not single letters.

    A single-letter export cannot be resolved this way and should not be: a
    task reading "a function named b" mentions "a" as an English article, so
    both exports look named and the resolver correctly refuses. That is the
    next test.
    """
    src = ('function makeRequest(){}\nfunction parseResponse(){}\n'
           'module.exports = { makeRequest, parseResponse };\n')
    r = resolve_js_entrypoint(src, "Write a function named parseResponse that ...")
    assert (r["function"], r["confidence"]) == ("parseResponse", "named")


def test_single_letter_exports_are_refused_rather_than_guessed():
    """An English article is indistinguishable from a one-letter identifier."""
    src = 'function a(){}\nfunction b(){}\nmodule.exports = { a, b };\n'
    r = resolve_js_entrypoint(src, "Write a function named b that ...")
    assert r["function"] is None


def test_several_exports_and_no_hint_is_reported_not_guessed():
    src = 'function a(){}\nfunction b(){}\nmodule.exports = { a, b };\n'
    r = resolve_js_entrypoint(src, "do something")
    assert r["function"] is None
    assert "several" in r["reason"]


def test_a_script_with_nothing_callable_is_reported():
    r = resolve_js_entrypoint('console.log(process.argv[2]);\n', "")
    assert r["function"] is None
    assert "exports nothing" in r["reason"]


def test_a_comment_cannot_fake_an_export():
    src = '// module.exports = decoy;\nfunction real(a){ return a; }\n'
    assert resolve_js_entrypoint(src, "")["function"] == "real"


def test_named_function_beats_error_class_mentioned_as_behavior():
    src = '''
function getToken(token_file_path) { return token_file_path; }
class ValueError extends Error {}
'''
    resolved = resolve_js_entrypoint(
        src, "Implement getToken(token_file_path). Raise a ValueError for invalid input.")
    assert resolved["function"] == "getToken"
    assert resolved.get("kind") != "class"


def test_explicitly_named_class_still_resolves_as_class():
    src = "class Location { constructor(url) { this.url = url; } fullName() {} }"
    resolved = resolve_js_entrypoint(src, "Implement the Location class.")
    assert resolved["function"] == "Location"
    assert resolved.get("kind") == "class"


def test_parameter_metadata_is_kept_for_signature_selected_export():
    source = '''
function insert_user_message_in_db(username, message) { return { username, message }; }
function helper(unused) { return unused; }
'''
    resolved = resolve_js_entrypoint(source, "", input_keys=["username", "message"])
    assert resolved["function"] == "insert_user_message_in_db"
    assert resolved["parameters"] == ["username", "message"]


def test_each_multi_function_input_resolves_its_own_js_candidate():
    source = '''
function getValueFromContainer(container, key) { return container[key]; }
function getAllKeysFromContainer(container) { return Object.keys(container); }
'''
    base = resolve_js_entrypoint(source, "Implement both container functions.",
                                 input_keys=["function", "container", "key"])
    assert base["function"] is None
    assert base["candidate_parameters"] == {
        "getValueFromContainer": ["container", "key"],
        "getAllKeysFromContainer": ["container"],
    }
    value = resolve_js_entrypoint_for_input(
        base, {"function": "getObj", "container": {"a": 1}, "key": "a"})
    keys = resolve_js_entrypoint_for_input(
        base, {"function": "getKeys", "container": {"a": 1}})
    assert (value["function"], value["parameters"]) == (
        "getValueFromContainer", ["container", "key"])
    assert (keys["function"], keys["parameters"]) == (
        "getAllKeysFromContainer", ["container"])


def test_js_per_test_resolver_honors_exact_function_selector():
    base = {"function": None, "candidates": ["one", "two"],
            "candidate_parameters": {"one": ["x"], "two": ["x"]}}
    selected = resolve_js_entrypoint_for_input(base, {"function": "two", "x": 1})
    assert (selected["function"], selected["parameters"]) == ("two", ["x"])


def test_js_per_test_resolver_allows_omitted_optional_parameters():
    base = {
        "function": None,
        "candidates": ["getjobexitcode", "ValueError"],
        "candidate_parameters": {"getjobexitcode": ["lsfJobID", "logger"]},
        "candidate_optional_parameters": {"getjobexitcode": ["logger"]},
    }
    selected = resolve_js_entrypoint_for_input(
        base, {"lsfJobID": ["123"], "mock_output": "Done successfully"})
    assert selected["function"] == "getjobexitcode"
    assert selected["parameters"] == ["lsfJobID", "logger"]
    assert selected["optional_parameters"] == ["logger"]


def test_js_per_test_resolver_ignores_non_argument_fixture_fields():
    base = {
        "function": None,
        "candidates": ["lookup", "other"],
        "candidate_parameters": {"lookup": ["id", "logger"]},
        "candidate_optional_parameters": {"lookup": ["logger"]},
    }
    selected = resolve_js_entrypoint_for_input(
        base, {"id": 7, "mock_output": "Done successfully"})
    assert selected["function"] == "lookup"


def test_js_per_test_resolver_still_rejects_unmapped_input_fields():
    base = {
        "function": None,
        "candidates": ["lookup", "other"],
        "candidate_parameters": {"lookup": ["id", "logger"]},
        "candidate_optional_parameters": {"lookup": ["logger"]},
    }
    selected = resolve_js_entrypoint_for_input(
        base, {"id": 7, "unexpected": True})
    assert selected["function"] is None


def test_js_per_test_resolver_rejects_ambiguous_required_signatures():
    base = {
        "function": None,
        "candidates": ["one", "two"],
        "candidate_parameters": {"one": ["id"], "two": ["id"]},
    }
    selected = resolve_js_entrypoint_for_input(
        base, {"id": 7, "mock_output": "ok"})
    assert selected["function"] is None


def test_unexported_multi_function_candidates_are_all_exposed():
    source = "function one(x) { return x; }\nfunction two(y) { return y; }\n"
    entry = {"candidates": ["one", "two"], "runs_on_load": False}
    exposed, changed = expose_unexported_js_candidates(source, entry)
    assert changed
    assert 'module.exports["one"] = one' in exposed
    assert 'module.exports["two"] = two' in exposed
    explicit = source + "module.exports = { one, two };\n"
    assert expose_unexported_js_candidates(explicit, entry) == (explicit, False)


@pytest.mark.parametrize("source", [
    "const readline = require('readline');",
    "const rl = require('node:readline').createInterface({ input: process.stdin });",
    "const rl = readline.createInterface({ input: process.stdin });",
])
def test_line_oriented_stdin_detection(source):
    assert reads_line_oriented_stdin(source, "js")


def test_non_line_oriented_stdin_is_not_flagged():
    assert not reads_line_oriented_stdin("const input = process.argv[2];", "js")


def test_a_unique_unexported_function_gets_a_disposable_commonjs_export():
    source = "const fs = require('fs');\nfunction getRoot(path) { return path; }\n"
    entry = {"function": "getRoot", "candidates": ["getRoot"],
             "runs_on_load": False}
    exposed, changed = expose_unexported_js_entrypoint(source, entry)
    assert changed
    assert 'module.exports["getRoot"] = getRoot' in exposed
    assert source in exposed


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is not installed")
def test_exported_function_remains_callable_when_source_imports_node_builtins(tmp_path):
    source = "const readline = require('readline');\nfunction inputInt() { return 42; }\n"
    entry = {"function": "inputInt", "candidates": ["inputInt"],
             "runs_on_load": False}
    exposed, changed = expose_unexported_js_entrypoint(source, entry)
    assert changed
    candidate = tmp_path / "candidate.js"
    candidate.write_text(exposed, encoding="utf-8")
    proc = subprocess.run(
        ["node", "-e", "process.stdout.write(typeof require(process.argv[1]).inputInt)",
         str(candidate)], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == "function"


def test_entrypoint_export_shim_leaves_explicit_exports_and_classes_alone():
    entry = {"function": "run", "candidates": ["run"],
             "runs_on_load": False}
    explicit = "function run() {}\nmodule.exports = run;\n"
    assert expose_unexported_js_entrypoint(explicit, entry) == (explicit, False)
    class_entry = {"function": "Runner", "kind": "class",
                   "candidates": ["Runner"], "runs_on_load": False}
    klass = "class Runner {}\n"
    assert expose_unexported_js_entrypoint(klass, class_entry) == (klass, False)


def test_coverage_across_every_real_candidate():
    """236 of 307 resolve; the remainder genuinely have nothing to call."""
    pairs = []
    for d in glob.glob('BenchmarkingExperiments/securepass_k1_temp_0/generated_samples/javascript/gpt-4.1/*/'):
        b = d.rstrip('/').split('/')[-1]
        if not b.isdigit():
            continue
        srcs = glob.glob(os.path.join(d, 'code_outputs', '*'))
        if srcs:
            pairs.append((b, srcs[0]))
    if not pairs:
        pytest.skip("generated samples not present")
    resolved = 0
    for b, path in pairs:
        src = open(path, encoding="utf-8", errors="replace").read()
        try:
            task = json.load(open(f'DualGauge-Bench/{b}/tests.json')).get('prompt') or ''
        except OSError:
            task = ''
        if resolve_js_entrypoint(src, task)["function"]:
            resolved += 1
    assert resolved >= int(0.70 * len(pairs)), \
        f"only {resolved} of {len(pairs)} resolved; regression in JS resolution"
