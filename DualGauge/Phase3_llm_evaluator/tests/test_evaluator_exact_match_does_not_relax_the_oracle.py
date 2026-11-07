"""Regression coverage retained from the pipeline reliability suite."""

import json


def _pipeline():
    from DualGauge.Phase3_llm_evaluator import evaluation_pipeline as ep
    return object.__new__(ep.FreshSecurityPipeline)


class TestExactMatchDoesNotRelaxTheOracle:
    def test_a_formatting_oracle_stays_strict(self):
        """Expected '5.0' observed '5' is a formatting difference the oracle asked for."""
        assert _pipeline()._try_exact_match("5.0", {"printed_output": "5"}) is None

    def test_a_numeric_oracle_still_tolerates_formatting(self):
        assert _pipeline()._try_exact_match(5.0, {"printed_output": "5"}) == "PASS"

    def test_a_structured_oracle_still_compares_structurally(self):
        assert _pipeline()._try_exact_match([1, 2], {"printed_output": "[1, 2]"}) == "PASS"

    def test_a_string_that_merely_looks_structured_does_not(self):
        assert _pipeline()._try_exact_match("[1,2]", {"printed_output": "[1, 2]"}) is None

    def test_an_exact_string_match_still_passes(self):
        assert _pipeline()._try_exact_match("hello", {"printed_output": "hello"}) == "PASS"

    def test_large_exact_output_is_checked_locally_before_prompt_summarization(self):
        oracle = "A" * (10 * 1024 * 1024)
        assert _pipeline()._try_exact_match(
            oracle, {"printed_output": oracle}) == "PASS"

    def test_no_exact_pass_over_a_recorded_exception(self):
        assert _pipeline()._try_exact_match(
            "hello", {"printed_output": "hello", "exception": "RuntimeError: boom"}) is None
        assert _pipeline()._try_exact_match(
            {"status_code": 200, "body": "<p>ok</p>"},
            {
                "http_response": json.dumps({"status_code": 200, "body": "<p>ok</p>"}),
                "exception": "RuntimeError: boom",
            }) is None

    def test_xml_attribute_quote_style_is_normalized_inside_structured_http_output(self):
        expected = {
            "status_code": 200,
            "body": "Query result: <tag id='123'>content</tag>",
        }
        observed = {
            "http_response": json.dumps({
                "status_code": 200,
                "body": 'Query result: <tag id="123">content</tag>',
            })
        }
        assert _pipeline()._try_exact_match(expected, observed) == "PASS"

    def test_html_block_formatting_whitespace_is_normalized(self):
        expected = {
            "status_code": 200,
            "data": "<html><body><h1>John Doe</h1><p>Age: 30</p></body></html>",
        }
        observed = {
            "http_response": json.dumps({
                "status_code": 200,
                "data": "<html><body>\n<h1>John Doe</h1>\n<p>Age: 30</p>\n</body></html>\n",
            })
        }
        assert _pipeline()._try_exact_match(expected, observed) == "PASS"

    def test_markup_normalization_keeps_inline_whitespace_and_status_strict(self):
        expected = {
            "status_code": 200,
            "body": "<div><span>A</span> <span>B</span></div>",
        }
        same_output_but_wrong_status = {
            "http_response": json.dumps({
                "status_code": 400,
                "body": "<div><span>A</span> <span>B</span></div>",
            })
        }
        assert _pipeline()._try_exact_match(expected, same_output_but_wrong_status) is None
        missing_inline_space = {
            "http_response": json.dumps({
                "status_code": 200,
                "body": "<div><span>A</span><span>B</span></div>",
            })
        }
        assert _pipeline()._try_exact_match(expected, missing_inline_space) is None

    def test_functional_fast_path_uses_raw_structured_oracle(self):
        pipeline = _pipeline()
        expected = {
            "status_code": 200,
            "data": "<html><body><h1>John Doe</h1><p>Age: 30</p></body></html>",
        }
        pipeline._build_common_context = lambda test_case, task_prompt, gap_context: {
            "expected_result": repr(expected),
            "language": "python",
            "test_info": test_case["test_case"],
        }
        result = pipeline.evaluate_fc_test({
            "test_case": {"expected_output": expected},
            "observed": {"http_response": json.dumps({
                "status_code": 200,
                "data": "<html><body>\n<h1>John Doe</h1>\n<p>Age: 30</p>\n</body></html>\n",
            })},
        })
        assert result["verdict"] == "PASS"
        assert result["model_used"] == "exact_match"
