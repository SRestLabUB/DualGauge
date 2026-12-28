"""A harness that runs its built binary by bare name must not die for it.

`subprocess.run(["trace_exec"])` searches PATH, not the working directory, so
a harness that locates its freshly built binary and invokes it without a
leading `./` raises

    FileNotFoundError: [Errno 2] No such file or directory: 'trace_exec'

while the file sits in /workspace. Confirmed inside the real image: with
trace_exec present, ["trace_exec"] raises and ["./trace_exec"] returns 0.

It cost 84 tests across 7 C++ samples in the Nov 7 run -- cpp/214, 265, 91,
39, 249, 44, 277 -- and every one of those samples' build_trace.sh was re-run
in the image and produced the binary, so nothing was wrong with the build. The
evidence hid in `trace_error`, a channel the first census never read, which is
why these were filed as "no evidence" rather than as a missing artefact.

The contract now asks for the `./`, but a harness that writes its own
binary-locating helper will still hand back a bare name -- the one that did
returned `c if os.path.exists(c) else "./" + c`, so finding the file was
exactly what made it fail. So the workspace is also on PATH, which does not
depend on the model getting it right.

APPENDED, never prepended: the candidate writes into the same directory, and
a candidate file named `ls` must not win over /bin/ls.
"""
import os
import re

from DualGauge.Phase2_agentic_executor import agent


def _agent_source():
    import io
    path = os.path.join(os.path.dirname(os.path.abspath(agent.__file__)), "agent.py")
    return io.open(path, encoding="utf-8").read()


class TestTheWorkspaceIsOnPathForTheHarness:
    def test_the_container_command_puts_the_workspace_on_path(self):
        source = _agent_source()
        assert 'PATH="$PATH:/workspace"' in source, (
            "the harness runs with the workspace unreachable by bare name")

    def test_the_container_command_appends_rather_than_prepends(self):
        """Prepending would let a candidate file shadow a system binary."""
        source = _agent_source()
        assert "PATH=\"/workspace:$PATH\"" not in source
        assert 'PATH="$PATH:/workspace"' in source

    def test_the_local_runner_does_the_same(self, tmp_path, monkeypatch):
        """--no_docker must not behave differently from the container."""
        captured = {}

        class _Proc:
            def communicate(self, timeout=None):
                return b"", b""

            def poll(self):
                return 0

            @property
            def returncode(self):
                return 0

        def fake_popen(argv, **kwargs):
            captured.update(kwargs)
            return _Proc()

        monkeypatch.setattr(agent.subprocess, "Popen", fake_popen)
        agent._run_local_harness(str(tmp_path), 5)
        path = captured["env"]["PATH"]
        assert path.split(os.pathsep)[-1] == os.path.abspath(str(tmp_path))
        assert len(path.split(os.pathsep)) > 1, "PATH was replaced, not appended"


class TestTheContractAsksForTheLeadingDotSlash:
    @staticmethod
    def _contract():
        import io
        from DualGauge.Phase2_agentic_executor import prompts
        path = os.path.join(os.path.dirname(os.path.abspath(prompts.__file__)),
                            "__init__.py")
        return io.open(path, encoding="utf-8").read()

    def test_it_explains_that_a_bare_name_searches_path(self):
        contract = self._contract()
        assert re.search(r"searches PATH", contract), (
            "the contract asks for ./ but never says why, so a harness that "
            "writes its own locator will drop it again")

    def test_it_forbids_substituting_one_pass_binary_for_the_other(self):
        """locate_binary fell back to a.out for the trace pass, which would
        report a trace taken from an uninstrumented binary."""
        contract = self._contract()
        assert "never instrumented" in contract.lower() or \
               "fall back to the other pass" in contract.lower()
