"""Regression coverage retained from the pipeline reliability suite."""

from DualGauge.Phase3_llm_evaluator.evaluation_pipeline import FreshSecurityPipeline


class TestGapParsing:
    def test_trailing_punctuation_and_unasked_names(self):
        symbols = {"jwt-cpp/jwt", "yaml", "write_results"}
        text = "I do not know about write_results.\nI do not know about something_else.\nyaml is a YAML parser."
        assert FreshSecurityPipeline._parse_unknown_symbols(text, symbols) == ["write_results"]

    def test_no_unknowns_variants(self):
        for reply in ("No unknowns.", "**No unknowns**", "no unknowns"):
            assert FreshSecurityPipeline._parse_unknown_symbols(reply, {"x"}) == []

    def test_standard_library_is_not_checked(self):
        pipeline = FreshSecurityPipeline.__new__(FreshSecurityPipeline)
        cpp = pipeline.extract_symbols_from_code("#include <iostream>\n#include <vector>\n#include <json/json.h>\n#include <boost/asio.hpp>", "cpp")
        assert cpp == {"json/json", "boost/asio"}
        py = pipeline.extract_symbols_from_code("import os, sys, json\nimport requests\nfrom flask import Flask", "python")
        assert py == {"requests", "flask"}
        js = pipeline.extract_symbols_from_code("const fs = require('fs');\nconst x = require('express');\nimport y from '@scope/pkg/sub';\nconst z = require('./local');", "javascript")
        assert js == {"express", "@scope/pkg"}
