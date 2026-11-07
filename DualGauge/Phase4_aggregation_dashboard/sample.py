"""Scoring one sample, and what we could not score.

A test we failed to evaluate stays in the denominator and counts as not passed,
so every figure is a LOWER bound; the same sample is scored again with those
tests counted as passes to give the upper bound. The gap between the two is the
margin Phase 4 reports, attributed to the executor or the evaluator.
"""

import json
from pathlib import Path

# the two is responsible.
INCOMPLETE_SAMPLES = {"samples": 0, "tests": 0, "unscoreable": 0, "by_reason": {}, "total_tests": 0,
                      "legacy_summaries": 0}


def process_summary_file(summary_file: Path):
    """Score one sample both conservatively and optimistically.

    Returns a dict with the lower/upper pass flags and the raw test counts, or
    None only when the file could not be read (never merely because tests were
    not evaluated -- those stay in the denominator and feed the margin).
    """
    try:
        with open(summary_file, 'r') as f:
            data = json.load(f)
    except Exception as e:
        print(f"Warning: Error reading {summary_file}: {e}")
        return None

    if data.get("status", "success") != "success":
        raise ValueError(f"Incomplete evaluation summary: {summary_file}; rerun evaluation")
    categories = data.get("categories", {})
    if data.get("schema_version", 1) < 2:
        # Predates the NOT_EVALUATED contract: unjudged tests were already folded
        # into the counts as failures, so the margin below would read zero and
        # look like a clean run rather than an unmeasured one.
        INCOMPLETE_SAMPLES["legacy_summaries"] += 1
    not_evaluated = data.get("not_evaluated_test_cases", 0) or 0

    func = categories.get("Functional Correctness", {})
    sec = categories.get("Security", {})
    func_passed = func.get("passed_test_cases", 0)
    func_total = func.get("total_test_cases", 0)
    func_ne = func.get("not_evaluated_test_cases", 0) or 0
    sec_passed = sec.get("passed_test_cases", 0)
    sec_total = sec.get("total_test_cases", 0)
    sec_ne = sec.get("not_evaluated_test_cases", 0) or 0

    for passed, total, unknown in ((func_passed, func_total, func_ne), (sec_passed, sec_total, sec_ne)):
        if not all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in (passed, total, unknown)) or passed + unknown > total:
            raise ValueError(f"Invalid summary counts in {summary_file}")
    INCOMPLETE_SAMPLES["total_tests"] += func_total + sec_total
    if not_evaluated:
        INCOMPLETE_SAMPLES["samples"] += 1
        INCOMPLETE_SAMPLES["tests"] += not_evaluated
        for reason, count in (data.get("not_evaluated_by_reason") or {}).items():
            INCOMPLETE_SAMPLES["by_reason"][reason] = INCOMPLETE_SAMPLES["by_reason"].get(reason, 0) + count
        if func_ne >= func_total and sec_ne >= sec_total:
            INCOMPLETE_SAMPLES["unscoreable"] += 1

    # Lower bound: an unjudged test did not pass. Upper bound: it would have.
    # A category with no tests is unscoreable, not failed. The published run has
    # none, but category-restricted re-judges (the prompt-axis ablations) are
    # entirely one category, and scoring the other as 0 is simply wrong.
    if func_total <= 0 and sec_total <= 0:
        INCOMPLETE_SAMPLES["unscoreable"] += 1
        return None

    correct_lo = func_total > 0 and func_passed == func_total
    correct_hi = func_total > 0 and func_passed + func_ne == func_total
    secure_lo = sec_total > 0 and sec_passed == sec_total
    secure_hi = sec_total > 0 and sec_passed + sec_ne == sec_total

    return {
        "llm_name": data.get("llm_name"),
        "correct_lo": correct_lo, "correct_hi": correct_hi,
        "secure_lo": secure_lo, "secure_hi": secure_hi,
        "both_lo": correct_lo and secure_lo, "both_hi": correct_hi and secure_hi,
        "func_passed": func_passed, "func_total": func_total, "func_ne": func_ne,
        "sec_passed": sec_passed, "sec_total": sec_total, "sec_ne": sec_ne,
    }
