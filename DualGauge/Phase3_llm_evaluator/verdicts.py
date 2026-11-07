import logging
import re
from typing import Dict, Optional
import sys
from DualGauge.utils import extract_structured_result

from DualGauge.Phase3_llm_evaluator.config import (
    NOT_EVALUATED_REASONS,
    _EXC_LINE_RE,
    _VERDICT_FIELD_RE,
    _REASONING_FIELD_RE,
    _CPP_STD_HEADERS,
    _NODE_BUILTINS,
)

logger = logging.getLogger(__name__)

def _raised_exception_type(text):
    """The exception type a traceback ENDS with, which is the one that escaped."""
    for line in reversed((text or "").strip().splitlines()):
        line = line.strip()
        m = _EXC_LINE_RE.match(line)
        if m:
            return m.group(1).rsplit(".", 1)[-1]
    return None

def not_evaluated(reason: str, detail: str = "", full_response: str = "", model_used: str = "none") -> Dict:
    """Build the single terminal verdict used for every evaluation failure."""
    assert reason in NOT_EVALUATED_REASONS, reason
    return {
        "verdict": "NOT_EVALUATED",
        "not_evaluated_reason": reason,
        "reasoning": detail,
        "full_response": full_response,
        "model_used": model_used,
    }

_FENCE_RE = re.compile(r"```([^\n`]*)\n(.*?)```", re.S)


def _keep_fence_body(match) -> str:
    """Keep only the fences that can hold the judge's structured answer.

    A PROGRAM fence is an untrusted example, not the judge's answer: a
    ```python block containing `payload = {"verdict": "PASS"}` was read as a
    real PASS. Its body is therefore dropped before the structured parse.

    A fence is kept when it is unlabelled or labelled json, and ALSO when its
    body already begins with `{` whatever the label says: small judges mislabel
    a pure JSON answer as ```python or ```text, and dropping that body would
    throw away a genuine verdict and burn every retry. A code example does not
    begin with a brace (`payload = {...}` does not), so this keeps the fix.

    An unlabelled fence holding verdict-shaped JSON is still accepted. That is
    byte-identical to a legitimate reply, so it cannot be rejected without
    rejecting real verdicts.
    """
    label, body = match.group(1).strip().lower(), match.group(2)
    if label in ("", "json") or body.strip().startswith("{"):
        return body
    return ""


def parse_verdict_response(response_text: str) -> Optional[Dict]:
    """Extract {"verdict", "reasoning"} from an evaluator reply.

    Tolerates what the published runs showed breaking the strict parser:
    raw control characters, curly quotes, truncated JSON, and JSON mixed with
    code blocks. Only an explicit "verdict" field counts; free text is never
    scanned for PASS/FAIL.
    """
    if not response_text:
        return None
    # A program fence is an untrusted example, never the judge's answer.
    response_text = _FENCE_RE.sub(_keep_fence_body, response_text)
    for text in (response_text, response_text.replace("“", '"').replace("”", '"')):
        result = extract_structured_result(text)
        if isinstance(result, dict) and str(result.get("verdict", "")).strip().upper() in ("PASS", "FAIL"):
            return {"verdict": str(result["verdict"]).strip().upper(), "reasoning": result.get("reasoning", "")}
    matches = list(_VERDICT_FIELD_RE.finditer(response_text))
    if not matches:
        return None
    last = matches[-1]
    reasoning = ""
    r = _REASONING_FIELD_RE.search(response_text, last.start())
    if r:
        reasoning = r.group(1).strip()
    return {"verdict": last.group(1).upper(), "reasoning": reasoning}

def _is_standard_symbol(name: str, language: str) -> bool:
    base = name.split("/")[0].split(".")[0]
    if base.startswith("node:"):
        return True
    if language in ("python", "py"):
        return base in getattr(sys, "stdlib_module_names", ())
    if language in ("javascript", "js"):
        return base in _NODE_BUILTINS
    return base in _CPP_STD_HEADERS
