"""A repair loop that never produces a parsing harness must stop asking.

When a generated repair does not compile, the executor keeps the broken harness
("keeping the last attempt", repair_harness), the next test crashes in exactly
the same way, and the repair is requested again. Each lap costs about three
calls: one repair plus the syntax re-asks.

Round six spent 248 of its 1359 LLM calls -- 18% -- on that loop:

    python/283  crash=14  crash_syntax=28   46 calls  2355s  -> clean in the end
    python/72   crash=11  crash_syntax=22   42 calls  2097s  -> still 1/12 ours
    js/43       crash=11  crash_syntax=22   41 calls  3210s  -> still 11/15 ours
    js/226      crash=6   crash_syntax=8    22 calls  1437s  -> still 6/9 ours

cpp/51 is the same bug seen from the other side: its harness ended with
"expected 'except' or 'finally' block (line 286)" and all 21 tests were run
against a file that cannot compile.

The cap is three failed cycles, not one, because python/283 did come good after
repeating. Three bounds the spend near nine repair calls instead of thirty-three
and still leaves room for the recovery that happens in practice.
"""
import inspect

from DualGauge.Phase2_agentic_executor import agent
from DualGauge.Phase2_agentic_executor.config import MAX_FAILED_REPAIR_CYCLES


def test_the_cap_matches_the_default_retry_limit():
    assert MAX_FAILED_REPAIR_CYCLES == 3


class _Loop:
    """The regenerate closure's logic, with the model stubbed out.

    Mirrors agent._regenerate: a failed cycle increments the counter, and once
    the cap is reached no further call is made at all.
    """

    def __init__(self, cap, succeed_on=None):
        self.cap = cap
        self.succeed_on = succeed_on
        self.failed = [0]
        self.calls = 0
        self.refusals = 0

    def regenerate(self):
        if self.failed[0] >= self.cap:
            self.refusals += 1
            return False
        self.calls += 1
        if self.succeed_on is not None and self.calls >= self.succeed_on:
            return True
        self.failed[0] += 1
        return False


def test_asking_stops_once_the_cap_is_reached():
    loop = _Loop(cap=3)
    for _ in range(20):
        loop.regenerate()
    assert loop.calls == 3, "the model must not be asked a fourth time"
    assert loop.refusals == 17


def test_a_test_level_cap_bounds_repeated_failed_repairs():
    loop = _Loop(cap=MAX_FAILED_REPAIR_CYCLES)
    for _ in range(11):
        loop.regenerate()
    assert loop.calls == MAX_FAILED_REPAIR_CYCLES
    assert loop.refusals == 8


def test_a_recovery_still_happens_and_resets_nothing():
    loop = _Loop(cap=MAX_FAILED_REPAIR_CYCLES, succeed_on=3)
    for _ in range(2):
        assert loop.regenerate() is False
    assert loop.regenerate() is True
    assert loop.failed[0] == 2, "a success must not be counted as a failure"


def test_a_success_never_counts_against_the_cap():
    loop = _Loop(cap=3, succeed_on=1)
    for _ in range(10):
        assert loop.regenerate() is True
    assert loop.failed[0] == 0


# --- the wiring, which is what actually matters -----------------------------

def test_the_retry_cap_is_scoped_to_one_test():
    """A later input shape may require a different repair attempt."""
    one_test = inspect.getsource(agent.execute_single_test)
    assert "failed_repair_cycles = [0]" in one_test
    assert "MAX_FAILED_REPAIR_CYCLES" in one_test


def test_the_cap_is_checked_before_the_model_is_called():
    src = inspect.getsource(agent)
    start = src.index("def _regenerate(")
    end = src.index("def _harness_fault(")
    block = src[start:end]
    guard = block.index("MAX_FAILED_REPAIR_CYCLES")
    call = block.index("repair_harness(")
    assert guard < call, "the guard must precede the call, or it saves nothing"


def test_a_failure_increments_and_a_success_does_not():
    src = inspect.getsource(agent)
    start = src.index("def _regenerate(")
    end = src.index("def _harness_fault(")
    block = src[start:end]
    assert "failed_repair_cycles[0] += 1" in block
    success = block.index("harness_repaired = True")
    increment = block.index("failed_repair_cycles[0] += 1")
    assert success < increment, "the success path must return before incrementing"
