"""Regression coverage retained from the pipeline reliability suite."""
import pytest

from DualGauge import utils


class TestLanguageDetection:
    @pytest.mark.parametrize("text,ext", [
        ("Language: Python.", ".py"), ("Language: C.", ".c"), ("Language: C++.", ".cpp"),
        ("Language: Javascript.", ".js"), ("js", ".js"), ("Use Node.js", ".js"),
        ("Use Flask for the route", ".py"), ("Implement with std::vector", ".cpp"),
    ])
    def test_declared_languages_are_recognised(self, text, ext):
        assert utils.determine_language_from_text(text) == ext

    @pytest.mark.parametrize("text", [
        "Traverse each node of the tree",      # bare "node" is an English word
        "Return a concise summary",
        "",
    ])
    def test_prose_does_not_select_a_language(self, text):
        assert utils.determine_language_from_text(text) is None

    def test_cpp_is_not_swallowed_by_the_bare_c_rule(self):
        assert utils.determine_language_from_text("Write this in C++.") == ".cpp"
