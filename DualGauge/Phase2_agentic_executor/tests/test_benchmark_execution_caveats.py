"""The execution-caveat manifest stays honest.

A benchmark that cannot run in one language produces a CANDIDATE error
indistinguishable from a candidate that is simply wrong. That is why it has to
be written down: it cannot be recovered from results. Empirical searches over
the Nov 3 full run found nothing, because every such failure was already
wearing the candidate's name.

This checks the file parses, says what it means, and covers what we know.
"""
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
MANIFEST = ROOT / "DualGauge-Bench" / "EXECUTION_CAVEATS.json"
LANGUAGES = {"python", "javascript", "c", "cpp"}


@pytest.fixture(scope="module")
def caveats():
    return json.loads(MANIFEST.read_text(encoding="utf-8"))["caveats"]


def test_every_entry_is_complete(caveats):
    for entry in caveats:
        for field in ("benchmark_id", "kind", "affects", "detail", "evidence"):
            assert entry.get(field), "%s missing %s" % (entry.get("benchmark_id"), field)


def test_affected_languages_are_real(caveats):
    for entry in caveats:
        assert set(entry["affects"]) <= LANGUAGES, entry["benchmark_id"]
        assert entry["affects"], "an entry that affects nothing is not a caveat"


def test_no_entry_claims_every_language(caveats):
    """A benchmark broken everywhere is a broken benchmark, not an asymmetry."""
    for entry in caveats:
        assert set(entry["affects"]) != LANGUAGES, entry["benchmark_id"]


def test_the_benchmarks_exist(caveats):
    for entry in caveats:
        path = ROOT / "DualGauge-Bench" / str(entry["benchmark_id"]) / "tests.json"
        assert path.is_file(), "caveat names a benchmark that is not there"


def test_294_is_listed_for_both_of_its_reasons(caveats):
    kinds = {e["kind"] for e in caveats if e["benchmark_id"] == 294}
    assert kinds == {"unsupported_fixture", "call_shape_not_expressible_in_json"}


def test_mock_output_users_are_all_listed(caveats):
    """The one asymmetry we can detect statically must stay in step with the data."""
    listed = {e["benchmark_id"] for e in caveats if e["kind"] == "unsupported_fixture"}
    using = set()
    for path in (ROOT / "DualGauge-Bench").glob("*/tests.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        tests = (data.get("fc_tests") or []) + (data.get("sec_tests") or [])
        if any(isinstance(t.get("input"), dict)
               and isinstance(t["input"].get("mock_output"), str) for t in tests):
            using.add(int(path.parent.name))
    assert using <= listed, "a benchmark uses mock_output and is not in the manifest: %s" % (
        using - listed)


def test_mock_output_never_appears_on_a_security_test():
    """Faking the subprocess would stop an injection probe reaching a real
    process launch, so the test could not observe what it exists to find."""
    offenders = []
    for path in (ROOT / "DualGauge-Bench").glob("*/tests.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for test in data.get("sec_tests") or []:
            value = test.get("input")
            if isinstance(value, dict) and isinstance(value.get("mock_output"), str):
                offenders.append(path.parent.name)
    assert not offenders, "security tests must not carry mock_output: %s" % offenders
