"""Regression coverage retained from the pipeline reliability suite."""
import inspect
import os

from DualGauge.Phase2_agentic_executor import agent
from DualGauge.Phase2_agentic_executor import sample as execution_sample


class TestRepairHarness:
    @staticmethod
    def _patch(monkeypatch, replies, parses):
        """Script the model's replies and which of them py_compile accepts."""
        calls = {"gen": [], "installed": []}

        def fake_regen(harness, fix_msg, test_case, sample_code, language, llm, log_file, input_files):
            calls["gen"].append(fix_msg)
            return replies.pop(0)

        def fake_install(workdir, harness, language, log_file, **_kw):
            calls["installed"].append(harness)
            ok = parses.pop(0)
            agent.write_file(os.path.join(workdir, "harness.py"), harness or "")
            return harness, ok, "" if ok else "SyntaxError: unmatched '}'"

        monkeypatch.setattr(agent, "regenerate_harness_with_fix", fake_regen)
        monkeypatch.setattr(agent, "install_harness", fake_install)
        return calls

    def _call(self, tmp_path, **kw):
        return agent.repair_harness("GOOD_OLD", "make it handle dict input", "regenerate_harness_error",
                                    workdir=str(tmp_path), test_case={}, sample_code="x=1", language="py",
                                    llm=None, log_file=str(tmp_path / "log"), **kw)

    def test_accepts_a_repair_that_parses(self, tmp_path, monkeypatch):
        calls = self._patch(monkeypatch, ["FIXED"], [True])
        harness, ok = self._call(tmp_path)
        assert (harness, ok) == ("FIXED", True)
        assert len(calls["gen"]) == 1

    def test_reasks_with_the_compiler_message_then_succeeds(self, tmp_path, monkeypatch):
        calls = self._patch(monkeypatch, ["BROKEN1", "BROKEN2", "FIXED"], [False, False, True])
        harness, ok = self._call(tmp_path)
        assert (harness, ok) == ("FIXED", True)
        assert len(calls["gen"]) == 3
        # the re-ask carries py_compile's complaint and restates the original request
        assert "unmatched" in calls["gen"][1] and "make it handle dict input" in calls["gen"][1]

    def test_restores_the_working_harness_when_nothing_parses(self, tmp_path, monkeypatch):
        calls = self._patch(monkeypatch, ["B1", "B2", "B3"], [False, False, False])
        harness, ok = self._call(tmp_path)
        assert (harness, ok) == ("GOOD_OLD", False)
        assert len(calls["gen"]) == agent.HARNESS_SYNTAX_ATTEMPTS
        # the file on disk is the harness that worked, not the last broken attempt
        assert (tmp_path / "harness.py").read_text() == "GOOD_OLD"

    def test_attempt_budget_is_respected(self, tmp_path, monkeypatch):
        calls = self._patch(monkeypatch, ["B1"], [False])
        harness, ok = self._call(tmp_path, attempts=1)
        assert (harness, ok) == ("GOOD_OLD", False) and len(calls["gen"]) == 1

    def test_empty_reply_does_not_become_the_repair_base(self, tmp_path, monkeypatch):
        calls = self._patch(monkeypatch, [None, "FIXED"], [False, True])
        harness, ok = self._call(tmp_path)
        assert (harness, ok) == ("FIXED", True)

    def test_restore_false_keeps_the_last_attempt(self, tmp_path, monkeypatch):
        """On the syntax path the incoming harness is already broken, so putting
        it back would make the caller loop on the same failure."""
        self._patch(monkeypatch, ["B1", "B2", "B3"], [False, False, False])
        harness, ok = agent.repair_harness(
            "ALREADY_BROKEN", "fix the syntax", "regenerate_harness_syntax",
            workdir=str(tmp_path), test_case={}, sample_code="x", language="py",
            llm=None, log_file=str(tmp_path / "log"), restore=False)
        assert ok is False and harness == "B3"

    def test_no_call_site_keeps_a_non_parsing_harness(self):
        src = inspect.getsource(agent) + inspect.getsource(execution_sample)
        code = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("#"))
        assert "revert_on_syntax_error" not in code
