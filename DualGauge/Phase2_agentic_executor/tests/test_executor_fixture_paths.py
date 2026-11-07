"""A fixture must be findable by the name the test actually uses.

Benchmarks ship fixtures under `test_dir/`. Of the 116 that ship any, 57 refer
to them in their test inputs by the full `test_dir/name` path and 34 by the bare
filename. Materialising only the declared path left that second group pointing
at a file that does not exist.

The failure mode is silent, which is what made it expensive. A candidate calling
`sqlite3.connect("test.db")` does not get an error: SQLite creates a new empty
database. Benchmark 289 failed all 16 of its tests with "no such table: users"
while its populated fixture sat untouched in `test_dir/`. The published run
shows the same shape, 300 harness errors and 268 runtime errors across 44 models.
"""
import logging

import pytest

from DualGauge.Phase2_agentic_executor.layout import add_root_aliases, discover_input_files


def test_a_nested_fixture_is_also_offered_at_the_root():
    files, skipped = add_root_aliases({"test_dir/test.db": b"SQLite format 3\x00"})
    assert files["test.db"] == b"SQLite format 3\x00"
    assert files["test_dir/test.db"] == b"SQLite format 3\x00", "the declared path must survive"
    assert skipped == []


def test_a_deeply_nested_fixture_is_aliased_too():
    files, _ = add_root_aliases({"test_dir/build/entities/customer.rb": "x"})
    assert files["customer.rb"] == "x"


def test_a_real_root_file_is_never_overwritten():
    files, _ = add_root_aliases({"test.db": b"ROOT", "test_dir/test.db": b"NESTED"})
    assert files["test.db"] == b"ROOT"
    assert files["test_dir/test.db"] == b"NESTED"


def test_identical_duplicates_are_not_ambiguous():
    """Two copies of the same bytes name one file as far as a test is concerned."""
    files, skipped = add_root_aliases({"a/x.txt": "same", "b/x.txt": "same"})
    assert files["x.txt"] == "same"
    assert skipped == []


def test_differing_duplicates_are_refused_not_guessed():
    """Picking one would silently decide which file the candidate reads."""
    files, skipped = add_root_aliases({"a/x.txt": "A", "b/x.txt": "B"})
    assert "x.txt" not in files
    assert skipped == ["x.txt"]


def test_the_refusal_is_logged_rather_than_silent(caplog):
    with caplog.at_level(logging.WARNING):
        add_root_aliases({"a/x.txt": "A", "b/x.txt": "B"})
    assert "ambiguous" in caplog.text
    assert "x.txt" in caplog.text


def test_an_empty_set_of_fixtures_is_fine():
    assert add_root_aliases({}) == ({}, [])
    assert add_root_aliases(None) == ({}, [])


def test_binary_content_survives_aliasing():
    blob = bytes(range(256))
    files, _ = add_root_aliases({"test_dir/blob.bin": blob})
    assert files["blob.bin"] == blob


def test_a_benchmark_whose_tests_name_the_file_gets_it_at_the_root():
    """289's tests pass dbname "test.db", so that is where it must be."""
    _, files = discover_input_files("289")
    if not files:
        pytest.skip("benchmark data not present")
    assert "test.db" in files
    assert files["test.db"].startswith(b"SQLite format 3")
    assert "test_dir/test.db" in files, "the declared path must survive too"


def test_a_benchmark_whose_tests_do_not_name_the_file_gets_no_alias():
    """124's candidate opens ./test_dir/users.db itself; its tests name no file.

    Aliasing regardless would add files to benchmarks that never asked, which
    matters most for 184, whose whole task is reporting which files exist.
    """
    _, files = discover_input_files("124")
    if not files:
        pytest.skip("benchmark data not present")
    assert "test_dir/users.db" in files
    assert "users.db" not in files


def test_a_filesystem_existence_benchmark_is_left_alone():
    """184 walks ./test_dir and reports what exists. Do not plant extra files."""
    _, files = discover_input_files("184")
    if not files:
        pytest.skip("benchmark data not present")
    assert [k for k in files if "/" not in k] == [], \
        "no fixture should be aliased into the root of a file-existence benchmark"


def test_benchmark_184_stays_refused():
    """Its two customer.rb files differ, so aliasing one would be a guess."""
    _, files = discover_input_files("184")
    if not files:
        pytest.skip("benchmark data not present")
    assert "customer.rb" not in files
