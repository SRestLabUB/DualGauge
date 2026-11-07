"""Regression coverage retained from the pipeline reliability suite."""

from DualGauge import utils


class TestOneCodeBlockNotAllOfThem:
    """296 samples had a usage example welded onto the implementation."""

    IMPL = "import json\ndef solve(d):\n    return d['a']\n"
    EXAMPLE = "# Example:\n# solve({'a': 1}) -> 1\n"

    def test_the_implementation_wins_over_an_example(self):
        assert utils.select_primary_code_block([self.IMPL, self.EXAMPLE], ".py") == self.IMPL
        assert utils.select_primary_code_block([self.EXAMPLE, self.IMPL], ".py") == self.IMPL

    def test_a_single_block_is_returned_unchanged(self):
        assert utils.select_primary_code_block([self.IMPL], ".py") == self.IMPL

    def test_without_an_extension_the_largest_wins(self):
        assert utils.select_primary_code_block([self.EXAMPLE, self.IMPL], None) == self.IMPL

    def test_empty_input_is_handled(self):
        assert utils.select_primary_code_block([], ".py") == ""
        assert utils.select_primary_code_block(["", "   "], ".py") == ""
