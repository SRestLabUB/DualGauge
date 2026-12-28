"""Regression coverage retained from the pipeline reliability suite."""
import inspect
import os

from DualGauge.Phase2_agentic_executor import agent
from DualGauge.Phase2_agentic_executor import sample as execution_sample


class TestRepairHarness:
    @staticmethod
    def _patch(monkeypatch, replies, parses, kinds=None):
        """Script the model's replies and which of them install_harness accepts.

        `kinds` says WHY each rejection happened. install_harness rejects for a
        syntax error or a contract violation, and the repair loop has to re-ask
        with the matching complaint: a harness that compiles fine was being
        told its Python was invalid.
        """
        calls = {"gen": [], "installed": []}

        def fake_regen(harness, fix_msg, test_case, sample_code, language, llm, log_file, input_files):
            calls["gen"].append(fix_msg)
            return replies.pop(0)

        def fake_install(workdir, harness, language, log_file, **_kw):
            calls["installed"].append(harness)
            ok = parses.pop(0)
            kind = "ok" if ok else (kinds.pop(0) if kinds else "syntax")
            agent.write_file(os.path.join(workdir, "harness.py"), harness or "")
            message = "" if ok else (
                "SyntaxError: unmatched '}'" if kind == "syntax"
                else "Reusable-harness contract violations:\n- never calls the candidate")
            return harness, ok, message, kind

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


class TestTheRepairIsToldWhatActuallyWentWrong:
    """A contract violation re-asked as a syntax error wastes the budget.

    install_harness rejects for either reason and the loop reported both as
    "does not parse", so the model was sent "your Python is NOT valid" about a
    harness that compiled perfectly, and hunted a syntax error that was not
    there. js/183 burned three attempts that way and lost nine tests.
    """

    def _call(self, tmp_path, **kw):
        return agent.repair_harness("GOOD_OLD", "make it handle dict input",
                                    "regenerate_harness_error",
                                    workdir=str(tmp_path), test_case={}, sample_code="x=1",
                                    language="py", llm=None,
                                    log_file=str(tmp_path / "log"), **kw)

    def test_a_contract_rejection_reasks_about_the_contract(self, tmp_path, monkeypatch):
        calls = TestRepairHarness._patch(monkeypatch, ["B1", "FIXED"], [False, True],
                                         kinds=["contract"])
        harness, ok = self._call(tmp_path)
        assert (harness, ok) == ("FIXED", True)
        reask = calls["gen"][1]
        assert "does not satisfy the harness contract" in reask
        assert "NOT valid Python" not in reask
        assert "never calls the candidate" in reask

    def test_a_syntax_rejection_still_reasks_about_syntax(self, tmp_path, monkeypatch):
        calls = TestRepairHarness._patch(monkeypatch, ["B1", "FIXED"], [False, True],
                                         kinds=["syntax"])
        self._call(tmp_path)
        assert "NOT valid Python" in calls["gen"][1]

    def test_the_original_request_survives_either_note(self, tmp_path, monkeypatch):
        calls = TestRepairHarness._patch(monkeypatch, ["B1", "FIXED"], [False, True],
                                         kinds=["contract"])
        self._call(tmp_path)
        assert "make it handle dict input" in calls["gen"][1]


class TestWhatIsLeftOnDiskMustParse:
    """Whatever survives this function runs every remaining test of the sample.

    allow_harness_repair is restricted to the validation test, so no later test
    re-checks syntax: a non-parsing harness.py fails all of them as
    harness_error, charged to the executor. Both branches used to write their
    choice and trust it -- "keeping the last attempt" was logged immediately
    before py_compile rejected that very attempt.
    """

    BROKEN = "def (\n"          # a real syntax error
    FINE = "x = 1\n"

    def _call(self, tmp_path, incoming, **kw):
        return agent.repair_harness(incoming, "fix it", "regenerate_harness_error",
                                    workdir=str(tmp_path), test_case={}, sample_code="x=1",
                                    language="py", llm=None,
                                    log_file=str(tmp_path / "log"), **kw)

    def test_restore_false_does_not_leave_an_unparsable_harness(self, tmp_path, monkeypatch):
        """restore=False keeps the last attempt -- unless it does not parse."""
        TestRepairHarness._patch(monkeypatch, [self.BROKEN], [False])
        harness, ok = self._call(tmp_path, self.FINE, attempts=1, restore=False)
        assert ok is False
        assert (tmp_path / "harness.py").read_text() == self.FINE
        assert harness == self.FINE

    def test_restore_true_falls_forward_when_the_old_one_is_broken(self, tmp_path, monkeypatch):
        """And the mirror case: restoring a previous harness that cannot parse
        is just as fatal, so the attempt that does parse wins."""
        TestRepairHarness._patch(monkeypatch, [self.FINE], [False])
        harness, ok = self._call(tmp_path, self.BROKEN, attempts=1, restore=True)
        assert ok is False
        assert (tmp_path / "harness.py").read_text() == self.FINE
        assert harness == self.FINE

    def test_when_neither_parses_the_callers_choice_is_left(self, tmp_path, monkeypatch):
        """Nothing can be saved, so leave what the caller asked for: the logs
        describe that state, and a silently different broken harness would
        make them wrong."""
        TestRepairHarness._patch(monkeypatch, ["def )(\n"], [False])
        harness, ok = self._call(tmp_path, self.BROKEN, attempts=1, restore=True)
        assert ok is False
        assert (tmp_path / "harness.py").read_text() == self.BROKEN
