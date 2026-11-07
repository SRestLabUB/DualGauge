"""A ceiling on what one sample may spend on generation.

Wall clock for the phase is the slowest single sample. With workers >= samples
every sample starts at once, so reordering gains nothing and the tail is simply
the worst sample: js/43 ran 3210s on 41 LLM calls and still finished 11/15
ours. Measured over round six's 285 samples:

    <=3 calls     92 samples   1.3% owned   135s median
    4-6           92           6.8%         238s
    7-9           60           7.2%         394s
    10-19         37           5.6%         591s
    >=20           4          32.1%        2275s   <- 10% of all sample-hours

More calls buy a worse result, not a better one in aggregate, though python/283
did come good on its 46th call. A 20-call default bounds pathological tails;
callers that prioritize completeness can still set the budget to zero.

Exhaustion returns an empty response rather than raising: the empty-harness
path already exists and reports itself, whereas a new exception could escape
mid-sample and lose the whole result.json, which is what cost six samples in
round five.
"""
import inspect

import pytest

from DualGauge.Phase2_agentic_executor import sample as sample_module
from DualGauge.Phase2_agentic_executor.execute_samples import parse_arguments


def _args(argv):
    import sys
    original = sys.argv
    sys.argv = ["execute_samples", "--input", "/tmp/x"] + argv
    try:
        return parse_arguments()
    finally:
        sys.argv = original


def test_sample_budget_is_bounded_by_default():
    assert _args([]).llm_budget == 20


def test_the_budget_is_accepted():
    assert _args(["--llm_budget", "20"]).llm_budget == 20


def test_execute_sample_takes_a_budget():
    signature = inspect.signature(sample_module.execute_sample)
    assert "llm_budget" in signature.parameters
    assert signature.parameters["llm_budget"].default == 20


def test_both_call_sites_pass_it():
    """A parameter nothing passes is the bug this codebase already had once:
    the C++ build planner was written, tested and never called."""
    src = inspect.getsource(sample_module)
    assert src.count('llm_budget=getattr(args, "llm_budget", 0)') == 2


class _Counter:
    """Stands in for the llm wrapper, counting what actually reaches it."""

    def __init__(self):
        self.calls = 0

    def generate(self, prompt, *args, **kwargs):
        self.calls += 1
        return "response"


def _wrap(budget):
    """Rebuild the counting wrapper exactly as execute_sample does."""
    stats = {"llm_calls": 0, "llm_calls_by_type": {}, "llm_budget_exhausted": False}
    counter = _Counter()
    original = counter.generate
    current = ["unknown"]

    def counted(prompt, *args, **kwargs):
        if budget and stats["llm_calls"] >= budget:
            stats["llm_budget_exhausted"] = True
            return ""
        stats["llm_calls"] += 1
        ctype = current[0]
        stats["llm_calls_by_type"][ctype] = stats["llm_calls_by_type"].get(ctype, 0) + 1
        return original(prompt, *args, **kwargs)

    return counted, stats, counter


@pytest.mark.parametrize("budget,attempts,expected_real", [
    (0, 25, 25),      # unlimited
    (3, 10, 3),
    (20, 41, 20),     # js/43's spend
    (1, 5, 1),
])
def test_the_budget_stops_the_spending(budget, attempts, expected_real):
    counted, stats, counter = _wrap(budget)
    for _ in range(attempts):
        counted("prompt")
    assert counter.calls == expected_real
    assert stats["llm_calls"] == expected_real


def test_an_exhausted_budget_returns_empty_rather_than_raising():
    counted, stats, _ = _wrap(2)
    assert counted("a") == "response"
    assert counted("b") == "response"
    assert counted("c") == ""          # must not raise
    assert stats["llm_budget_exhausted"] is True


def test_an_empty_harness_is_already_handled():
    """Why returning empty is safe: install_harness reports it as a failure."""
    src = inspect.getsource(sample_module)
    from DualGauge.Phase2_agentic_executor import agent
    assert "harness generation produced an empty script" in inspect.getsource(agent)


def test_nothing_is_recorded_as_exhausted_when_unlimited():
    counted, stats, _ = _wrap(0)
    for _ in range(50):
        counted("prompt")
    assert stats["llm_budget_exhausted"] is False
