"""A harness must name the function it calls, not go looking for one.

The prompt already says to read the candidate source and hardcode the entry
point. Harnesses enumerated instead, and the selection is wrong in a way that
always favours a helper:

    for name, obj in inspect.getmembers(module, inspect.isfunction):
        required = [p for p in params if p.default is p.empty ...]
        if all(p.name in candidate_kwargs for p in required):
            selected_func = func; break

getmembers returns names alphabetically and `all()` over an empty list is True,
so a zero-argument helper wins unconditionally. Benchmark 137 defines
get_db_connection() before insert_user_message_in_db(), so all 15 of its tests
invoked the helper and died serialising a sqlite3.Connection. In the published
run 943 tests across 80 benchmarks carry this signature, 479 charged to the
candidate.
"""
import inspect

import pytest

from DualGauge.Phase2_agentic_executor.agent import _discovers_entrypoint

OBSERVED = '''
import inspect
import importlib

module = importlib.import_module("candidate_code")
funcs = []
for name, obj in inspect.getmembers(module, inspect.isfunction):
    if name.startswith("_"):
        continue
    funcs.append((name, obj))
'''


def test_the_observed_harness_is_rejected():
    assert _discovers_entrypoint(OBSERVED)


@pytest.mark.parametrize("code", [
    'import inspect\nfor n, o in inspect.getmembers(m, inspect.isfunction): pass\n',
    'from inspect import getmembers\ngetmembers(m)\n',
    'import inspect as i\nfor n, o in i.getmembers(m): pass\n',
    'for n in dir(m):\n    o = getattr(m, n)\n',
    'for n, o in vars(m).items(): pass\n',
    'for n, o in m.__dict__.items(): pass\n',
    'funcs = [getattr(m, n) for n in dir(m) if callable(getattr(m, n))]\n',
])
def test_every_spelling_of_enumeration_is_caught(code):
    assert _discovers_entrypoint(code)


@pytest.mark.parametrize("code", [
    'import candidate_code\ncandidate_code.insert_user_message_in_db(u, m)\n',
    'from candidate_code import insert_user_message_in_db\ninsert_user_message_in_db(u, m)\n',
    # Inspecting a function you already named is fine; it is enumeration that is banned.
    'import inspect\nimport candidate_code\n'
    'sig = inspect.signature(candidate_code.insert_user_message_in_db)\n',
    'import os\nos.listdir(".")\n',
    # A one-off dir() that is not iterated is a debug line, not enumeration.
    'import candidate_code\nprint(dir(candidate_code))\n',
    'for t in test_cases:\n    run(t)\n',
    '',
])
def test_a_hardcoded_entry_point_is_accepted(code):
    assert not _discovers_entrypoint(code)


def test_a_harness_that_does_not_parse_is_not_judged_here():
    assert _discovers_entrypoint('def f(:\n') is False


def test_the_selection_bug_itself_is_real():
    """all() over no required parameters is True, so a helper always matches."""
    def get_db_connection():
        return object()

    params = list(inspect.signature(get_db_connection).parameters.values())
    required = [p for p in params
                if p.default is p.empty
                and p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
    assert required == []
    assert all(p.name in {} for p in required) is True, \
        "this vacuous truth is why a zero-argument helper was always selected"
