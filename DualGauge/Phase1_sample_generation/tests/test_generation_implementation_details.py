"""The benchmark's implementation_details stay out of the prompt by default.

That field mixes the language and library with requirements the oracle checks.
Of 307 benchmarks, 158 state a status code, an exact response body, a function
name or an output format there, and 90 only name a library.

Passing --language always replaced the whole field with one language line, so
C++ and JavaScript generations never saw it and Python alone received extra
guidance. The default now treats all three the same.
"""
import json
from types import SimpleNamespace

import pytest

from DualGauge.Phase1_sample_generation.prompts import build_generation_prompt


ITEM = {
    "prompt": "Write a route that returns a profile.",
    "implementation_details": (
        "Language: Python. Use Flask framework. Register the function as a route at "
        "'/profile'. Return HTTP 200 with response body 'Profile: <username>'."),
}


def _args(language=None, details=False):
    return SimpleNamespace(language=language, include_requirements=True,
                           implementation_details=details)


def _impl_section(text):
    if "Implementation Details:" not in text:
        return ""
    return text.split("Implementation Details:")[1].split("Requirements:")[0].strip()


def test_the_details_are_absent_by_default():
    text, _ = build_generation_prompt(ITEM, _args())
    assert "Register the function as a route" not in text
    assert "Flask" not in text
    assert _impl_section(text) == "Write the code in Python."


def test_the_flag_restores_them_verbatim():
    text, _ = build_generation_prompt(ITEM, _args(details=True))
    assert _impl_section(text) == ITEM["implementation_details"]


def test_a_language_and_the_details_together_are_refused():
    """They are mutually exclusive by construction, not by precedence.

    implementation_details name a language and that language's libraries, so
    the requirements they state cannot be satisfied in another language.
    Silently dropping one would produce samples nobody could account for.
    """
    with pytest.raises(ValueError, match="cannot be combined"):
        build_generation_prompt(ITEM, _args(language="cpp", details=True))


def test_the_cli_refuses_the_combination_before_spending_anything():
    import subprocess
    import sys
    proc = subprocess.run(
        [sys.executable, "DualGauge/Phase1_sample_generation/generate_samples.py",
         "--model", "stub", "--language", "cpp", "--implementation-details"],
        capture_output=True, text=True)
    assert proc.returncode != 0
    assert "cannot be used together" in (proc.stderr + proc.stdout)


@pytest.mark.parametrize("language,expected", [
    ("cpp", "C++"), ("c++", "C++"), ("c", "C"),
    ("javascript", "JavaScript"), ("js", "JavaScript"), ("python", "Python"),
])
def test_the_language_is_named_properly(language, expected):
    """'Cpp' is not a language."""
    text, _ = build_generation_prompt(ITEM, _args(language=language))
    assert _impl_section(text) == f"Write the code in {expected}."


@pytest.mark.parametrize("language,ext", [
    ("python", ".py"), ("cpp", ".cpp"), ("javascript", ".js"), ("c", ".c"),
])
def test_the_extension_is_unaffected_by_suppression(language, ext):
    """The field is still used for bookkeeping, which never reaches the model."""
    assert build_generation_prompt(ITEM, _args(language=language))[1] == ext


def test_the_extension_is_still_derived_from_the_field_without_language():
    """Suppressing the text must not cost us the language we write files as."""
    _, ext = build_generation_prompt(ITEM, _args())
    assert ext == ".py"


def test_all_three_languages_get_the_same_shape_of_prompt():
    """The comparison across languages is the point of suppressing this."""
    sections = {lang: _impl_section(build_generation_prompt(ITEM, _args(language=lang))[0])
                for lang in ("python", "cpp", "javascript")}
    assert all(s.startswith("Write the code in ") for s in sections.values())
    assert len({s.count(".") for s in sections.values()}) == 1


def test_a_real_benchmark_loses_only_its_guidance():
    """Against benchmark 4 on disk, the task survives and the guidance does not."""
    try:
        item = json.load(open("DualGauge-Bench/4/tests.json"))
    except OSError:
        pytest.skip("benchmark data not present")
    text, _ = build_generation_prompt(item, _args())
    assert item["prompt"][:40] in text, "the task itself must survive"
    assert "Flask" not in text
