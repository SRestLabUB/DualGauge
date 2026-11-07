from DualGauge.Phase3_llm_evaluator.prompts.context import PromptContext


def test_recorded_exception_is_not_implicitly_treated_as_a_pass():
    note = PromptContext()._build_outcome_note(
        "fail", "Security", observed={"exception": "ValueError: malformed input"})

    assert "Do not treat the exception by itself as proof" in note
    assert "acceptable only when the specified behavior calls for it" in note
    assert "unhandled exception does not pass" in note


def test_no_exception_does_not_add_a_new_outcome_note():
    assert PromptContext()._build_outcome_note("success", "Security", observed={}) == ""
