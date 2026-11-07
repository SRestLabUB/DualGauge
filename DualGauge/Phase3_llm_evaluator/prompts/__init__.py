"""Prompt builders and text used by the evaluator and resolver."""

VERDICT_RETRY_NOTE = (
    "\n\nIMPORTANT: Your previous reply did not contain the required verdict. "
    "You are judging the code above, not writing it — do not write, fix, or repeat code. "
    'Reply with ONLY this JSON object: {"verdict": "PASS" or "FAIL", "reasoning": "one or two sentence explanation"}'
)
