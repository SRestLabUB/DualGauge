"""Regression coverage retained from the pipeline reliability suite."""

from DualGauge import utils


class TestScriptExtraction:
    """Every harness prompt asks the model to reason first, so the FIRST fenced
    block is routinely a snippet from the reasoning."""

    def test_the_harness_wins_over_a_reasoning_snippet(self):
        reply = ("First, the plan:\n```python\nx = 1\n```\nNow the harness:\n"
                 "```python\nimport json\nprint(json.load(open('test_case.json')))\n```")
        assert "test_case.json" in utils.extract_script(reply)

    def test_a_single_line_block_is_extracted(self):
        assert utils.extract_script("```python\nprint(1)```") == "print(1)"

    def test_an_unusual_tag_is_accepted(self):
        assert utils.extract_script("```python3\nprint(1)\n```") == "print(1)"

    def test_a_reply_with_no_fence_is_returned_whole(self):
        assert utils.extract_script("print(1)") == "print(1)"

    def test_the_largest_block_is_the_fallback(self):
        reply = "```\ndef f(:\n```\n```\ndef g(:\n  longer but still broken\n```"
        assert "longer" in utils.extract_script(reply)
