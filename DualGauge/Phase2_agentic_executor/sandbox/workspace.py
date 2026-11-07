"""Restore benchmark-owned files between test cases without retaining mutations."""
import shutil
import subprocess
import tempfile
from pathlib import Path

from DualGauge.config.constants import DEFAULT_DOCKER_IMAGE_PYTHON


def remove_as_root(workspace, names, image=DEFAULT_DOCKER_IMAGE_PYTHON, timeout=60):
    """Delete paths the host cannot, from inside a throwaway container.

    The container runs as root and leaves root-owned files and DIRECTORIES in
    the bind-mounted workspace. A root-owned file in a directory we own can be
    replaced by renaming over it, but a root-owned directory cannot be written
    at all: round six lost cpp/39, js/39 and js/57 outright on
    'workspace/resources/.tmp-h6ar4ni_', because even the temporary file could
    not be created. The host has no way to fix that, and root inside the
    container is not worth giving up, so the cleanup happens where root is.

    Returns the names it could not remove. A missing or broken Docker is not
    fatal here: the caller already reports what it could not reset.
    """
    if not names:
        return []
    targets = [f"/workspace/{name}" for name in names if name not in ("", ".", "..")
               and "/" not in name]
    if not targets:
        return list(names)
    try:
        done = subprocess.run(
            ["docker", "run", "--rm", "-v", f"{workspace}:/workspace", image,
             "rm", "-rf", *targets],
            capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return list(names)
    if done.returncode != 0:
        return list(names)
    return [name for name in names if (Path(workspace)/name).exists()]


class WorkspaceState:
    """Snapshot inputs and reset them before every independent test.

    Candidate/build/harness artifacts and service-control files remain owned by
    the executor. All other entries, including SQLite files, return to baseline.
    """
    def __init__(self, workspace):
        self.workspace = Path(workspace)
        self.storage = tempfile.TemporaryDirectory(prefix='dualgauge-state-')
        self.baseline = Path(self.storage.name)
        self.names = []
        for path in self.workspace.iterdir():
            if self._control(path.name):
                continue
            self.names.append(path.name)
            self._copy(path, self.baseline/path.name)

    @staticmethod
    def _control(name):
        return name.startswith(('candidate_code.', 'instrumented_code.', '.svc_', '__pycache__')) or name in {
            'harness.py', 'node_modules', '.venv', 'package.json', 'package-lock.json', 'build_flags.txt', 'py_instrumenter.py', 'cpp_instrumenter.py',
            'js_instrumenter.js', 'service_context.json', 'trace.txt', 'request_output.txt',
            'output.dat', 'input.dat', 'test_case.json',
            # Executor-owned, written once per sample: never reset between tests.
            'dualgauge_server.py', 'entrypoint.json', 'build_clean.sh', 'build_trace.sh',
            'flask_app.json', 'express_handler.json',
            'dualgauge_flask_launcher.py', 'dualgauge_express_launcher.js',
        }

    @staticmethod
    def _copy(source, target):
        if source.is_symlink():
            target.symlink_to(source.readlink())
        elif source.is_dir():
            shutil.copytree(source, target, symlinks=True)
        else:
            shutil.copy2(source, target)

    def restore(self):
        """Reset to baseline. Returns the entries it could not reset.

        An empty list means the next test genuinely starts from the benchmark's
        own fixtures. Anything else means it does not, and the caller must say
        so rather than let one test's leftovers silently become the next test's
        starting state.

        Entries are handled one at a time because the container runs as root:
        a file it wrote is root-owned in the bind-mounted workspace, and the
        host cannot unlink it. Aborting on the first such file would leave the
        workspace half reset with no record of which half.
        """
        failed = []
        stubborn = []
        for path in list(self.workspace.iterdir()):
            if self._control(path.name):
                continue
            try:
                if path.is_dir() and not path.is_symlink():
                    shutil.rmtree(path)
                else:
                    path.unlink()
            except OSError as exc:
                stubborn.append(path.name)
                failed.append(f"{path.name}: {exc.strerror or exc}")
        if stubborn:
            # Root wrote them, so root removes them. Whatever goes this way is
            # no longer a failure, and the baseline copy below can proceed.
            still_there = remove_as_root(self.workspace, stubborn)
            cleaned = set(stubborn) - set(still_there)
            failed = [entry for entry in failed
                      if entry.split(":", 1)[0] not in cleaned]
        for name in self.names:
            try:
                target = self.workspace/name
                if target.exists() or target.is_symlink():
                    continue            # could not be removed above; leave it
                self._copy(self.baseline/name, target)
            except OSError as exc:
                failed.append(f"{name}: {exc.strerror or exc}")
        return failed

    def close(self):
        self.storage.cleanup()
