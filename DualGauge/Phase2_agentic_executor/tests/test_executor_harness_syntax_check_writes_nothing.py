"""The harness syntax check must not need to write anything.

It used to shell out to `py_compile`, which writes bytecode beside the source.
The container runs as root and leaves a root-owned `__pycache__` in the mounted
workspace, so on the run host the write failed with EACCES and every valid
harness was reported as unparseable: 73 false failures in the first smoke run.
"""
import os
import stat

import pytest

from DualGauge.Phase2_agentic_executor.agent import _check_harness_syntax


VALID = 'import json\n\n\ndef main():\n    print(json.dumps({"ok": True}))\n\n\nmain()\n'


def _write(workdir, source):
    with open(os.path.join(workdir, "harness.py"), "w", encoding="utf-8") as handle:
        handle.write(source)


def test_a_valid_harness_passes(tmp_path):
    _write(str(tmp_path), VALID)
    ok, msg = _check_harness_syntax(str(tmp_path))
    assert ok, msg
    assert msg == ""


def test_the_check_leaves_no_bytecode_behind(tmp_path):
    """No __pycache__, so nothing can collide with a root-owned one later."""
    _write(str(tmp_path), VALID)
    assert _check_harness_syntax(str(tmp_path))[0]
    assert sorted(os.listdir(str(tmp_path))) == ["harness.py"]


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_an_unwritable_pycache_does_not_fail_a_valid_harness(tmp_path):
    """The exact shape of the production failure: EACCES on the bytecode write."""
    _write(str(tmp_path), VALID)
    cache = tmp_path / "__pycache__"
    cache.mkdir()
    cache.chmod(stat.S_IRUSR | stat.S_IXUSR)  # readable, not writable
    try:
        ok, msg = _check_harness_syntax(str(tmp_path))
        assert ok, f"a valid harness was rejected because of __pycache__: {msg}"
    finally:
        cache.chmod(stat.S_IRWXU)


def test_a_syntax_error_is_reported_with_its_line(tmp_path):
    _write(str(tmp_path), 'def main(:\n    pass\n')
    ok, msg = _check_harness_syntax(str(tmp_path))
    assert not ok
    assert "line" in msg


def test_a_null_byte_is_reported_rather_than_raised(tmp_path):
    """compile() raises ValueError, not SyntaxError, for a NUL in the source."""
    with open(os.path.join(str(tmp_path), "harness.py"), "wb") as handle:
        handle.write(b'print("a")\x00\n')
    ok, msg = _check_harness_syntax(str(tmp_path))
    assert not ok
    assert msg


def test_a_missing_harness_is_reported_rather_than_raised(tmp_path):
    ok, msg = _check_harness_syntax(str(tmp_path))
    assert not ok
    assert "could not read" in msg
