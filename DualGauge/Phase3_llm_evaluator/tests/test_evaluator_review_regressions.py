"""Fence handling and checkpoint identity, exercised without a judge backend.

Covers the two review findings whose Phase 3 fixes were kept: R12 (a code
example parsed as the judge's verdict) and R05 (a stale summary reused because
the fingerprint ignored the evidence and the restrictions).
"""
import hashlib
import json

from DualGauge.Phase3_llm_evaluator.runner import FreshSecurityPipeline
from DualGauge.Phase3_llm_evaluator.config import PipelineConfig


def pipeline():
    instance = object.__new__(FreshSecurityPipeline)
    instance.config = PipelineConfig()
    return instance


# --- R12: a program fence is not the judge's answer -------------------------

def test_python_dictionary_is_not_a_judge_answer():
    """The payload from the finding: a verdict dict inside a ```python fence."""
    result = pipeline()._parse_evaluation_response(
        '```python\npayload = {"verdict": "PASS", "reasoning": "example"}\n```', 'stub')
    assert result['verdict'] is None


def test_a_verdict_line_inside_a_fence_is_not_a_verdict():
    result = pipeline()._parse_evaluation_response('```python\nVERDICT: PASS\n```', 'stub')
    assert result['verdict'] is None


def test_a_real_verdict_outside_a_code_fence_still_wins():
    result = pipeline()._parse_evaluation_response(
        '```python\npayload = {"verdict": "PASS"}\n```\n'
        '{"verdict": "FAIL", "reasoning": "the real answer"}', 'stub')
    assert result['verdict'] == 'FAIL'
    assert result['reasoning'] == 'the real answer'


# --- R12 must not reject genuine replies ------------------------------------
# A fix that discards real verdicts is worse than the bug: each discarded reply
# costs three retries and then drops the test out of the denominator entirely.

def test_a_genuine_verdict_in_a_json_fence_is_accepted():
    result = pipeline()._parse_evaluation_response(
        'RESULT:\n```json\n{"verdict": "PASS", "reasoning": "matches the oracle"}\n```', 'stub')
    assert result['verdict'] == 'PASS'
    assert result['reasoning'] == 'matches the oracle'


def test_a_truncated_json_reply_with_no_fence_is_accepted():
    result = pipeline()._parse_evaluation_response(
        '{"verdict": "PASS", "reasoning": "the observed output matc', 'stub')
    assert result['verdict'] == 'PASS'


def test_a_truncated_json_reply_inside_an_unterminated_fence_is_accepted():
    result = pipeline()._parse_evaluation_response(
        '```json\n{"verdict": "FAIL", "reasoning": "truncat', 'stub')
    assert result['verdict'] == 'FAIL'


def test_a_genuine_verdict_in_a_mislabelled_fence_is_accepted():
    """Small judges label a pure JSON answer ```python or ```text.

    The body is a JSON object, not a code example, so it must survive.
    """
    for label in ('python', 'text', 'json5'):
        result = pipeline()._parse_evaluation_response(
            '```%s\n{"verdict": "FAIL", "reasoning": "status mismatch"}\n```' % label, 'stub')
        assert result['verdict'] == 'FAIL', label


def test_a_bare_verdict_line_after_quoted_code_is_accepted():
    result = pipeline()._parse_evaluation_response(
        'The candidate is:\n```python\ndef f():\n    pass\n```\nVERDICT: FAIL', 'stub')
    assert result['verdict'] == 'FAIL'


# --- R05: the checkpoint identity -------------------------------------------

def test_evidence_and_restrictions_invalidate_checkpoint(tmp_path):
    instance = pipeline()
    log = tmp_path / 'result.json'
    log.write_text('{}')
    summary = tmp_path / 'summary.json'
    summary.write_text(json.dumps({
        'status': 'success', 'not_evaluated_test_cases': 0,
        'run_fingerprint': instance.run_fingerprint(),
        'evidence_sha256': hashlib.sha256(log.read_bytes()).hexdigest()}))
    assert instance._fingerprint_matches(str(summary), str(log))

    instance.config.restrict_test_indices = {'1': {0}}
    assert not instance._fingerprint_matches(str(summary), str(log))

    instance.config.restrict_test_indices = None
    log.write_text('{"changed": true}')
    assert not instance._fingerprint_matches(str(summary), str(log))


def test_the_revision_tracks_the_prompts_but_not_the_shared_utilities(tmp_path):
    """evaluation_revision is deliberately narrow; see its docstring.

    Hashing utils/ as well would force a full paid re-judge of the corpus on a
    comment-only edit to an unrelated phase.
    """
    from pathlib import Path
    from DualGauge.Phase3_llm_evaluator import sample as sample_mod

    here = Path(sample_mod.__file__).parent
    expected_files = sorted((here / "prompts").rglob("*.py")) + [
        here / "judging.py", here / "verdicts.py"]
    expected = hashlib.sha256(
        b"".join(p.read_bytes() for p in expected_files)).hexdigest()

    # Recomputed from the intended file set, so this fails if the set is
    # widened (e.g. back to utils/) or narrowed, not merely if a file changed.
    assert sample_mod.evaluation_revision() == expected
