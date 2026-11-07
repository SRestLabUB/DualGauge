"""A file the host cannot reopen must not take the whole sample down with it.

Containers run as root and leave root-owned files in the bind-mounted
workspace: instrumented_code.js, node_modules/, package.json, test_case.json.
Staging the next test then reopened test_case.json as the host user and got
EACCES, and the error escaped mid-sample rather than failing one test. Six
samples died that way in round five -- python/39 and cpp/39 on
resources/config.xsl, javascript/58, 221, 273 and 305 on test_case.json -- and
because they never wrote a result.json they left the run silently instead of
being counted anywhere.

A read-only file stands in for a root-owned one: permission bits are enforced
against the owner too, so opening a 0444 file for writing fails with EACCES for
everyone but root. The directory stays writable, which is the property the fix
relies on -- renaming over a file needs write permission on the directory, not
on the file.
"""
import json
import os

import pytest

from DualGauge.utils.utils import write_file


def _unwritable(path, content="stale"):
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(content)
    os.chmod(path, 0o444)
    return path


@pytest.fixture(autouse=True)
def _not_root():
    if os.geteuid() == 0:
        pytest.skip("root ignores the permission bits this test depends on")


def test_a_file_we_cannot_reopen_is_still_replaced(tmp_path):
    target = _unwritable(str(tmp_path / "test_case.json"))
    # The precondition: this is what the old write_file did, and it is why six
    # samples died.
    with pytest.raises(PermissionError):
        open(target, "w", encoding="utf-8").close()

    write_file(target, json.dumps({"input": "fresh"}))
    assert json.loads(open(target, encoding="utf-8").read()) == {"input": "fresh"}


def test_the_replacement_is_readable_by_whoever_reads_it_back(tmp_path):
    """The instrumenters read these files back, so 0600 from mkstemp is wrong."""
    target = str(tmp_path / "input.dat")
    write_file(target, "payload")
    assert os.stat(target).st_mode & 0o044, "the file must stay readable"


def test_binary_content_survives_the_same_path(tmp_path):
    target = _unwritable(str(tmp_path / "fixture.bin"))
    write_file(target, b"\x00\x01\x02binary")
    assert open(target, "rb").read() == b"\x00\x01\x02binary"


def test_a_fixture_in_a_nested_directory_is_still_created(tmp_path):
    """python/39 and cpp/39 died on resources/config.xsl, two levels down."""
    target = str(tmp_path / "resources" / "config.xsl")
    write_file(target, "<xsl:stylesheet/>")
    assert open(target, encoding="utf-8").read() == "<xsl:stylesheet/>"


def test_no_temporary_files_are_left_behind(tmp_path):
    write_file(str(tmp_path / "a.txt"), "one")
    write_file(_unwritable(str(tmp_path / "b.txt")), "two")
    leftovers = [n for n in os.listdir(tmp_path) if n.startswith(".tmp-")]
    assert not leftovers, f"temporary files left in the workspace: {leftovers}"


def test_a_directory_we_cannot_write_still_raises(tmp_path):
    """The fix must not turn a genuinely unwritable location into a silent no-op."""
    locked = tmp_path / "locked"
    locked.mkdir()
    target = str(locked / "out.txt")
    os.chmod(locked, 0o555)
    try:
        with pytest.raises(OSError):
            write_file(target, "nope")
    finally:
        os.chmod(locked, 0o755)


def test_an_unwritable_directory_with_a_writable_target_still_works(tmp_path):
    """Round six moved the failure to the temp file itself.

    `workspace/resources/.tmp-h6ar4ni_`: the container owns the DIRECTORY, so
    mkstemp cannot create anything beside the target. Writing the target in
    place is still possible when the target itself is ours, so that is the
    fallback rather than losing the sample.
    """
    locked = tmp_path / "resources"
    locked.mkdir()
    target = locked / "config.xsl"
    target.write_text("old", encoding="utf-8")
    os.chmod(locked, 0o555)              # no new files may be created here
    try:
        write_file(str(target), "<xsl:stylesheet/>")
        assert target.read_text(encoding="utf-8") == "<xsl:stylesheet/>"
        assert not [n for n in os.listdir(locked) if n.startswith(".tmp-")]
    finally:
        os.chmod(locked, 0o755)
