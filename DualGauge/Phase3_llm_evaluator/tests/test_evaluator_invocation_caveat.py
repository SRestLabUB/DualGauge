"""The caveat has to ask a question, not state facts the model may skip.

Phase 2 reports an unproven invocation instead of withholding the result, so
the judge must weigh it. The first wording gave four facts and required
nothing. The Nov 4 cohort measured what that bought: gapped tests passed at
45.2% against 54.0% for clean ones, so it was being weighed, but only **2.6%**
of the reasoning mentioned it at all.

It now asks one question the reasoning must answer -- could this output only
have come from the candidate's own logic -- and says what each answer means.
"""
import pytest

from DualGauge.Phase3_llm_evaluator.prompts.functional import (
    build_invocation_gap_note as functional_note,
)
from DualGauge.Phase3_llm_evaluator.prompts.security import (
    build_invocation_gap_note as security_note,
)

GAP = {"phase2": {"candidate_invocation_gap": "No driver receipt was recorded."}}


@pytest.mark.parametrize("note", [functional_note, security_note])
def test_nothing_is_added_when_there_is_no_gap(note):
    assert note({"phase2": {}}) == ""
    assert note({}) == ""
    assert note({"phase2": {"candidate_invocation_gap": None}}) == ""


@pytest.mark.parametrize("note", [functional_note, security_note])
def test_the_gap_phase_2_recorded_is_quoted(note):
    assert "No driver receipt was recorded." in note(GAP)


@pytest.mark.parametrize("note", [functional_note, security_note])
def test_it_asks_a_question_the_reasoning_must_answer(note):
    text = note(GAP)
    assert "Could this output only have come from the candidate's own logic?" in text
    assert "answer this in your reasoning" in text


@pytest.mark.parametrize("note", [functional_note, security_note])
def test_both_answers_are_given_a_meaning(note):
    text = note(GAP)
    assert "If yes" in text and "If no" in text
    # The shapes that are the harness's own output, not the candidate's.
    for shape in ("diagnostic", "echo of the input", "empty default", "generic error"):
        assert shape in text, shape


@pytest.mark.parametrize("note", [functional_note, security_note])
def test_absence_of_proof_is_not_called_a_failure(note):
    """The gate used to refuse these outright; the caveat must not re-import
    that by inviting an automatic FAIL."""
    text = note(GAP)
    assert "Absence of proof is not itself a failure" in text


def test_the_two_prompts_say_exactly_the_same_thing():
    """A security judge and a functional one must not be told different things
    about the same missing evidence."""
    assert functional_note(GAP) == security_note(GAP)


@pytest.mark.parametrize("builder,name", [
    ("functional", "functional"), ("security", "security")])
def test_the_note_reaches_the_prompt(builder, name):
    import inspect

    from DualGauge.Phase3_llm_evaluator.prompts import functional, security
    src = inspect.getsource(functional if name == "functional" else security)
    assert "build_invocation_gap_note(ctx)" in src, name


# --- it has to actually reach a prompt --------------------------------------

def test_the_context_carries_phase2():
    """The note was wired into both prompts and never once reached a judge.

    `_build_common_context` did not put `phase2` in the returned dict, so
    `build_invocation_gap_note(ctx)` read None and returned "" every time. Two
    full Phase 3 passes over the Nov 4 cohort were run before this was found,
    and the second was an A/B of two wordings neither of which was ever shown
    to anything. The 45.2%-versus-54.0% difference those runs measured is what
    gapped tests do on their own, not evidence that a judge weighed anything.
    """
    from DualGauge.Phase3_llm_evaluator.judging import TestEvaluator

    ctx = TestEvaluator._build_common_context(
        object.__new__(TestEvaluator),
        {"test_case": {"input": "x", "expected_output": "y"},
         "observed": {"printed_output": "out"},
         "candidate_code": "def f(): pass",
         "language": "py",
         "phase2": {"candidate_invocation_gap": "No driver receipt was recorded."}},
        "task", "")
    assert "phase2" in ctx
    assert ctx["phase2"]["candidate_invocation_gap"]
    assert "EVIDENCE CAVEAT" in functional_note(ctx)


def test_a_record_with_no_phase2_block_is_harmless():
    """Older logs have no phase2; they must still build a prompt."""
    from DualGauge.Phase3_llm_evaluator.judging import TestEvaluator

    ctx = TestEvaluator._build_common_context(
        object.__new__(TestEvaluator),
        {"test_case": {"input": "x"}, "observed": {}, "candidate_code": "x = 1",
         "language": "py"},
        "task", "")
    assert ctx["phase2"] == {}
    assert functional_note(ctx) == ""


def test_the_caveat_appears_in_a_built_functional_prompt():
    """End to end: a gapped record produces a prompt containing the caveat."""
    from DualGauge.Phase3_llm_evaluator.judging import TestEvaluator

    record = {"test_case": {"input": "x", "expected_output": "y"},
              "observed": {"printed_output": "out"},
              "candidate_code": "def f(): pass", "language": "py",
              "phase2": {"candidate_invocation_gap": "No driver receipt was recorded."}}
    ctx = TestEvaluator._build_common_context(object.__new__(TestEvaluator), record, "", "")
    note = functional_note(ctx)
    assert "Could this output only have come from the candidate's own logic?" in note
