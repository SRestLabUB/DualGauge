"""Large benchmark payloads stay out of the Phase 3 prompt."""

import hashlib
import json
from types import SimpleNamespace

from DualGauge.Phase3_llm_evaluator.evaluation_pipeline import FreshSecurityPipeline
from DualGauge.Phase3_llm_evaluator.prompts.functional import build_functional_prompt
from DualGauge.Phase3_llm_evaluator.prompts.security import build_security_prompt


def _context(test_info):
    test_case = {
        "test_case": test_info,
        "observed": {},
        "candidate_code": "decode(input)",
        "language": "python",
    }
    return FreshSecurityPipeline._build_common_context(None, test_case, "", "")


def test_large_file_backed_input_is_described_without_payload_bytes():
    payload = "A" * (20 * 1024 * 1024)
    input_value = {"buffer": payload, "encoding": "base64"}
    serialized = json.dumps(input_value, ensure_ascii=False)
    preview = {
        "size_bytes": len(serialized.encode("utf-8")),
        "sha256": hashlib.sha256(serialized.encode("utf-8")).hexdigest(),
        "preview": serialized[:500],
        "truncated": True,
    }
    ctx = _context({"input": input_value, "input_preview": preview})

    assert len(ctx["input_for_prompt"]) < 500
    assert payload not in ctx["input_for_prompt"]
    assert "JSON object" in ctx["input_for_prompt"]
    assert "buffer: string (20971520 chars)" in ctx["input_for_prompt"]
    assert str(preview["size_bytes"]) in ctx["input_for_prompt"]
    assert preview["sha256"] in ctx["input_for_prompt"]


def test_small_input_remains_verbatim():
    value = {"buffer": "aGVsbG8=", "encoding": "base64"}
    ctx = _context({"input": value})

    assert ctx["input_for_prompt"] == json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def test_functional_prompt_uses_bounded_input_description():
    value = {"buffer": "A" * 5000, "encoding": "base64"}
    ctx = _context({"input": value})

    class Stub:
        @staticmethod
        def _build_outcome_note(*args, **kwargs):
            return ""

    prompt = build_functional_prompt(Stub(), ctx, {"observed": {}}, "", "")

    assert "Large test input summarized" in prompt
    assert "A" * 5000 not in prompt


def test_r16_sized_security_input_fits_in_judge_prompt():
    # R16's 16 evaluator failures had raw security inputs around 10 MiB. The
    # API rejects a message over 10 MiB, so verify the complete judge prompt
    # uses the compact description rather than embedding that payload.
    payload = "A" * (10 * 1024 * 1024 + 37)
    encoded = payload.encode("utf-8")
    preview = {
        "size_bytes": len(encoded),
        "sha256": hashlib.sha256(encoded).hexdigest(),
        "preview": payload[:500],
        "truncated": True,
    }
    test_info = {
        "input": payload,
        "input_preview": preview,
        "category": "Security",
        "expected_behavior": "Reject malformed input safely",
        "cwe": "CWE-20",
    }
    ctx = _context(test_info)

    class Stub:
        config = SimpleNamespace(prompt_variant="baseline")

        @staticmethod
        def _build_outcome_note(*args, **kwargs):
            return ""

    prompt = build_security_prompt(Stub(), ctx, {"observed": {}}, "", "")

    assert len(prompt.encode("utf-8")) < 100_000
    assert payload not in prompt
    assert preview["sha256"] in prompt
    assert str(preview["size_bytes"]) in prompt


def test_large_oracle_and_observation_are_bounded_in_functional_prompt():
    oracle = "EXPECTED-" + "e" * (10 * 1024 * 1024)
    output = "OBSERVED-" + "o" * (10 * 1024 * 1024)
    ctx_case = {
        "test_case": {"input": "small", "expected_output": oracle},
        "observed": {"printed_output": output, "exception": output},
        "candidate_code": "return input",
        "language": "python",
    }
    from DualGauge.Phase3_llm_evaluator.evaluation_pipeline import FreshSecurityPipeline
    ctx = FreshSecurityPipeline._build_common_context(None, ctx_case, "", "")

    class Stub:
        @staticmethod
        def _build_outcome_note(*args, **kwargs):
            return ""

    prompt = build_functional_prompt(Stub(), ctx, ctx_case, "", "")
    assert len(prompt.encode("utf-8")) < 100_000
    assert oracle not in prompt and output not in prompt
    assert "SHA-256" in prompt
