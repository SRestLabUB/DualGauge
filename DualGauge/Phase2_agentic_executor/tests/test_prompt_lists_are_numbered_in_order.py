"""Numbered lists in the prompts must read 1, 2, 3, not 12, 13, 11, 10, 9.

Rules get appended as failures are found, and they landed wherever there was
room: `_HARNESS_RULES` ran 1-8 and then 12, 13, 11, 10, 9. The JavaScript client
requirements had two rule 3s and no rule 2, and the Python client requirements
began at 2. The model reads these as a numbered list, and a reader checking
"rule 11" against the log had to hunt for it.

This test is the reason the next appended rule has to be renumbered rather than
dropped at the end of the string.
"""
import ast
import re

import pytest

from DualGauge.Phase2_agentic_executor import prompts

PROMPTS_FILE = prompts.__file__


def _string_assignments():
    """Every module-level `NAME = "..."` in the prompts module."""
    src = open(PROMPTS_FILE, encoding="utf-8").read()
    for node in ast.parse(src).body:
        if not isinstance(node, ast.Assign):
            continue
        if not (isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)):
            continue
        target = node.targets[0]
        if isinstance(target, ast.Name):
            yield target.id, node.value.value


def _runs(text):
    """The numbered lists in one prompt.

    A number that does not continue the sequence starts a new list, which is
    how several independent lists in one prompt are told apart.
    """
    numbers = [int(m.group(1)) for m in re.finditer(r"(?m)^\s*(\d+)\.\s", text)]
    if len(numbers) < 2:
        return []
    runs, current = [], [numbers[0]]
    for number in numbers[1:]:
        if number >= current[-1]:
            current.append(number)
        else:
            runs.append(current)
            current = [number]
    runs.append(current)
    return runs


@pytest.mark.parametrize("name,text", sorted(_string_assignments()))
def test_every_numbered_list_starts_at_one_and_has_no_gaps(name, text):
    for run in _runs(text):
        assert run == list(range(1, len(run) + 1)), (
            f"{name} has a numbered list reading {run}; it must read "
            f"{list(range(1, len(run) + 1))}"
        )


def test_the_harness_rules_are_sequential_and_complete():
    """The list the checker was written for, named explicitly."""
    runs = _runs(prompts._HARNESS_RULES)
    assert len(runs) == 1, f"expected one list, found {runs}"
    assert runs[0] == list(range(1, len(runs[0]) + 1))
    assert len(runs[0]) >= 13, "rules were removed; update this floor deliberately"


def test_the_checker_would_catch_the_original_disorder():
    """Guard against the test passing because _runs stopped finding anything."""
    broken = "1. a\n2. b\n12. c\n13. d\n11. e\n10. f\n9. g\n"
    assert any(run != list(range(1, len(run) + 1)) for run in _runs(broken))
