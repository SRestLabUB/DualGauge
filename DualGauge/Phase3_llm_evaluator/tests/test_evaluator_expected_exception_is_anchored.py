"""Regression coverage retained from the pipeline reliability suite."""


def _pipeline():
    from DualGauge.Phase3_llm_evaluator import evaluation_pipeline as ep
    return object.__new__(ep.FreshSecurityPipeline)


class TestExpectedExceptionIsAnchored:
    CHAINED = ("Traceback (most recent call last):\nValueError: bad\n\n"
               "During handling of the above exception, another occurred:\n\nTypeError: worse")

    def test_the_escaping_exception_decides(self):
        from DualGauge.Phase3_llm_evaluator import evaluation_pipeline as ep
        assert ep._raised_exception_type(self.CHAINED) == "TypeError"

    def test_a_name_appearing_earlier_does_not_pass(self):
        assert _pipeline()._try_exact_match("ValueError", {"exception": self.CHAINED}) is None

    def test_the_right_name_still_passes(self):
        assert _pipeline()._try_exact_match("TypeError", {"exception": self.CHAINED}) == "PASS"
        assert _pipeline()._try_exact_match(
            "ValueError", {"exception": "Traceback:\nValueError: bad"}) == "PASS"

    def test_a_dotted_type_is_matched_on_its_last_segment(self):
        from DualGauge.Phase3_llm_evaluator import evaluation_pipeline as ep
        assert ep._raised_exception_type("lxml.etree.XMLSyntaxError: bad") == "XMLSyntaxError"
