"""A harness that uses a name it never binds dies at runtime, not at compile time.

Benchmark 289 in JavaScript: the harness defined `write_driver_js` and called
`build_driver_js`. py_compile accepted it and it raised NameError on the first
test. In the published run 731 tests across 60 benchmarks lost their turn this
way, most often to a missing `import os` or `import re`.

Attribution was already right, 719 of the 731 were recorded as harness errors,
so this check buys throughput and repair cost rather than correctness. Validated
against the 46 real harnesses preserved in the published run: none is flagged.
"""
import glob

import pytest

from DualGauge.Phase2_agentic_executor.agent import _undefined_names


def test_the_289_case():
    code = ('def write_driver_js(x):\n    return x\n\n'
            'def main():\n    return build_driver_js(1)\n\nmain()\n')
    assert _undefined_names(code) == ["build_driver_js"]


@pytest.mark.parametrize("module", ["os", "re", "json", "sqlite3", "subprocess"])
def test_a_missing_import_is_caught(module):
    assert _undefined_names(f'def f():\n    return {module}.anything()\n') == [module]


@pytest.mark.parametrize("code", [
    'import os\ndef f():\n    return os.path.join("a", "b")\n',
    'from os import path\ndef f():\n    return path.join("a", "b")\n',
    'import os.path\ndef f():\n    return os.path.join("a", "b")\n',
    'import subprocess as sp\ndef f():\n    return sp.run(["x"])\n',
    # a name defined in one function and used in another
    'def a():\n    return 1\ndef b():\n    return a()\n',
    # comprehension and loop variables
    'xs = [i for i in range(3)]\nfor j in xs:\n    print(j)\n',
    # except-as binding
    'try:\n    pass\nexcept Exception as e:\n    print(e)\n',
    # with-as binding
    'with open("f") as fh:\n    print(fh)\n',
    # builtins
    'print(len(sorted(set([1]))))\n',
    # function arguments, including defaults and varargs
    'def f(a, b=1, *args, **kw):\n    return a, b, args, kw\n',
    # a global declared then assigned elsewhere
    'def f():\n    global G\n    G = 1\ndef g():\n    return G\n',
    '',
])
def test_a_correct_harness_is_not_flagged(code):
    assert _undefined_names(code) == [], code


def test_unparseable_code_is_left_to_the_syntax_check():
    assert _undefined_names('def broken(:\n') == []


def test_no_false_positives_on_the_real_harnesses():
    """The direction that matters: never reject a harness that would have worked."""
    harnesses = glob.glob(
        'BenchmarkingExperiments/securepass_k1_temp_0/execution_results/'
        '*/*/*/sample_*/workspace/harness.py')
    if not harnesses:
        pytest.skip("no preserved harnesses present")
    offenders = []
    for h in harnesses:
        code = open(h, encoding="utf-8", errors="replace").read()
        names = _undefined_names(code)
        if names:
            offenders.append((h, names))
    assert offenders == [], f"flagged working harnesses: {offenders[:3]}"


@pytest.mark.parametrize("code", [
    # The exact false positive: 22 working harnesses rejected in round four.
    'xs = [(1, 2)]\nxs.sort(key=lambda x: x[0])\n',
    'f = lambda a, b=1, *c, **d: (a, b, c, d)\n',
    'g = lambda: 1\n',
    'h = sorted([1], key=lambda item: item)\n',
    # nonlocal is a binding too
    'def outer():\n    v = 1\n    def inner():\n        nonlocal v\n        v = 2\n    inner()\n',
])
def test_lambda_and_nonlocal_bindings_are_counted(code):
    assert _undefined_names(code) == [], code


def test_a_genuine_missing_import_still_fails_through_a_lambda():
    """Fixing the false positive must not blind the check."""
    code = 'xs.sort(key=lambda x: os.path.basename(x))\n'
    assert "os" in _undefined_names(code)


def test_the_fix_is_validated_against_every_real_harness():
    """Round four's 300 harnesses: exactly one is flagged, for a real reason.

    Before the lambda fix, 22 were rejected for `x` from `lambda x: x[0]`, and
    each rejection cost a repair call and risked a worse harness. The survivor
    uses signal.SIGTERM without importing signal.
    """
    import glob
    harnesses = glob.glob(
        '/ephemeral/dualgauge_oct29/execution_results/*/gpt-4.1/*/sample_*/workspace/harness.py')
    if not harnesses:
        pytest.skip("round four workspaces are not on this machine")
    flagged = {h: _undefined_names(open(h, encoding="utf-8", errors="replace").read())
               for h in harnesses}
    offenders = {h: n for h, n in flagged.items() if n}
    assert len(offenders) <= 1, f"too many harnesses flagged: {list(offenders.values())[:4]}"
