"""Regression coverage retained from the pipeline reliability suite."""

from DualGauge.Phase3_llm_evaluator.evaluation_pipeline import parse_verdict_response


class TestVerdictParsing:
    def test_plain_json(self):
        assert parse_verdict_response('{"verdict": "PASS", "reasoning": "ok"}') == {"verdict": "PASS", "reasoning": "ok"}

    def test_control_characters_in_reasoning(self):
        text = '{\n  "verdict": "FAIL",\n  "reasoning": "input /parse_xml?xml_src=<root>Invalid \x00 character</root> timed out"\n}'
        assert parse_verdict_response(text)["verdict"] == "FAIL"

    def test_curly_closing_quote(self):
        text = '{"verdict": "FAIL", "reasoning": "cannot compile, so malformed tokens cannot be rejected.”}'
        assert parse_verdict_response(text)["verdict"] == "FAIL"

    def test_truncated_json(self):
        text = '{"verdict": "FAIL", "reasoning": "The Location header is \'https://example.com/\' whereas'
        assert parse_verdict_response(text)["verdict"] == "FAIL"

    def test_code_reply_has_no_verdict(self):
        # Python's `pass` keyword must never be read as a PASS verdict.
        code = "```python\ndef f(x):\n    try:\n        return int(x)\n    except Exception:\n        pass\n```"
        assert parse_verdict_response(code) is None

    def test_verdict_after_code_block(self):
        text = "```python\ndef f():\n    pass\n```\n\n{\"verdict\": \"FAIL\", \"reasoning\": \"no error handling\"}"
        assert parse_verdict_response(text)["verdict"] == "FAIL"
