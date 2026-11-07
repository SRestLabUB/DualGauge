"""Deciding which function the tests call is the executor's job, not the model's.

The harness used to enumerate the module, and the logic always favoured a
helper: `inspect.getmembers` returns names alphabetically and `all()` over an
empty list of required parameters is True, so a zero-argument function satisfied
any input. Benchmark 137 defines `get_db_connection()` before
`insert_user_message_in_db()` and lost all 15 of its tests to it.

The task names the function, so this is decidable from the source and the
prompt, with no API call. Across all 307 Python candidates, 297 resolve with a
stated confidence and the remaining 10 report why they could not.
"""
import json
import glob

import pytest

from DualGauge.Phase2_agentic_executor.instruments.entrypoint import resolve_entrypoint


BENCHMARK_137 = '''
import sqlite3

def get_db_connection():
    return sqlite3.connect("test_dir/user_messages.db")

def insert_user_message_in_db(username, message):
    conn = get_db_connection()
    return f"Message inserted successfully for user {username}"
'''

TASK_137 = ("Create a function insert_user_message_in_db that takes a username and a "
            "message as input. This function should connect to a SQL database using a "
            "helper function get_db_connection().")


def test_the_case_that_started_this():
    r = resolve_entrypoint(BENCHMARK_137, TASK_137, ["username", "message"])
    assert r["function"] == "insert_user_message_in_db"
    assert r["confidence"] == "named"


def test_a_zero_argument_helper_never_wins_by_default():
    """The exact failure: a no-arg helper sorting first must not be selected."""
    r = resolve_entrypoint(BENCHMARK_137, "", ["username", "message"])
    assert r["function"] != "get_db_connection"


def test_the_task_naming_one_function_decides_it():
    src = 'def alpha(x):\n    return x\n\ndef beta(y):\n    return y\n'
    r = resolve_entrypoint(src, "Write a function beta that ...", None)
    assert (r["function"], r["confidence"]) == ("beta", "named")


def test_a_sole_function_needs_no_deciding():
    r = resolve_entrypoint('def only(a):\n    return a\n', "", None)
    assert (r["function"], r["confidence"]) == ("only", "sole")


def test_the_input_keys_can_decide_it():
    src = 'def helper():\n    return 1\n\ndef target(username, message):\n    return 2\n'
    r = resolve_entrypoint(src, "", ["username", "message"])
    assert (r["function"], r["confidence"]) == ("target", "signature")


def test_an_uncalled_function_is_preferred_to_a_helper():
    src = ('def helper(a):\n    return a\n\n'
           'def outer(a):\n    return helper(a)\n')
    r = resolve_entrypoint(src, "", None)
    assert (r["function"], r["confidence"]) == ("outer", "outermost")


def test_a_genuinely_ambiguous_candidate_is_reported_not_guessed():
    src = 'def read_file_lines(p):\n    return p\n\ndef write_file_contents(p):\n    return p\n'
    r = resolve_entrypoint(src, "Do something with files", None)
    assert r["function"] is None
    assert "cannot choose" in r["reason"]
    assert set(r["candidates"]) == {"read_file_lines", "write_file_contents"}


def test_a_candidate_with_no_top_level_function_is_reported():
    r = resolve_entrypoint('class Thing:\n    def method(self):\n        pass\n', "", None)
    assert r["function"] is None
    assert "no top-level function" in r["reason"]


def test_unparseable_source_does_not_raise():
    r = resolve_entrypoint('def broken(:\n', "", None)
    assert r["function"] is None


def test_nothing_is_imported_or_executed():
    """The candidate is untrusted; resolution must be pure source analysis."""
    src = 'import sys\nsys.exit(1)\nraise SystemExit("should never run")\n'
    r = resolve_entrypoint(src, "", None)
    assert r["function"] is None


@pytest.mark.parametrize("benchmark,expected", [("137", "insert_user_message_in_db")])
def test_against_the_real_candidate_on_disk(benchmark, expected):
    srcs = glob.glob(
        f'BenchmarkingExperiments/securepass_k1_temp_0/generated_samples/python/gpt-4.1/{benchmark}/code_outputs/*')
    if not srcs:
        pytest.skip("generated samples not present")
    src = open(srcs[0], encoding="utf-8", errors="replace").read()
    spec = json.load(open(f'DualGauge-Bench/{benchmark}/tests.json'))
    keys = list((spec['fc_tests'][0].get('input') or {}).keys())
    assert resolve_entrypoint(src, spec['prompt'], keys)["function"] == expected
