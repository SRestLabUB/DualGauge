"""Regression coverage retained from the pipeline reliability suite."""
import inspect
import pytest

from DualGauge.Phase2_agentic_executor import agent
from DualGauge.Phase2_agentic_executor import sample as execution_sample


class TestMaterializeHostileInputs:
    """213 samples in the published run produced no result.json at all because a
    single test input raised out of execute_sample. Benchmark 230's CWE-158
    payload is a NUL byte in a path -- the benchmark is right, the resolver was
    wrong -- and benchmark 298 has an empty file_path that resolved to the
    workspace directory itself."""

    NUL = {"input": {"video_file_path": "video.mp4\x00/etc/passwd", "max_bytes_to_read": 64}}
    EMPTY = {"input": {"file_path": "", "file_contents": None}}

    @pytest.mark.parametrize("test_case", [NUL, EMPTY])
    def test_unusable_path_does_not_raise(self, tmp_path, test_case):
        assert agent.materialize_test_files(test_case, str(tmp_path), str(tmp_path / "log")) == []

    @pytest.mark.parametrize("path", ["", "   ", "/", "///", "a\x00b"])
    def test_safe_path_rejects_unusable_values(self, tmp_path, path):
        assert agent._workspace_safe_path(str(tmp_path), path) is None

    @pytest.mark.parametrize("path", ["a.txt", "sub/a.txt", "../escape.txt", "/etc/shadow"])
    def test_safe_path_still_resolves_real_paths_inside_the_workspace(self, tmp_path, path):
        resolved = agent._workspace_safe_path(str(tmp_path), path)
        assert resolved is not None
        assert resolved.startswith(str(tmp_path))

    def test_a_normal_file_is_still_materialized(self, tmp_path):
        actions = agent.materialize_test_files(
            {"input": {"file_path": "sub/a.txt", "file_content": "hi"}}, str(tmp_path), str(tmp_path / "log"))
        assert len(actions) == 1
        assert (tmp_path / "sub" / "a.txt").read_text() == "hi"

    def test_cleanup_never_raises(self):
        src = inspect.getsource(execution_sample)
        assert "shutil.rmtree(workspace_dir, ignore_errors=True)" in src
