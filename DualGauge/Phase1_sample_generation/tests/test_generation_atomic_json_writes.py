"""Regression coverage retained from the pipeline reliability suite."""
import os

from DualGauge import utils


class TestAtomicJsonWrites:
    """Workers read-modify-write the setup cache; a plain open(w) truncates
    first, so a concurrent reader could see an empty file."""

    def test_a_reader_never_sees_a_partial_file(self, tmp_path):
        import threading
        path = str(tmp_path / "cache.json")
        utils.write_json(path, {"seed": True})
        errors = []

        def write():
            for i in range(150):
                try:
                    utils.write_json(path, {"k": i})
                except Exception as e:  # pragma: no cover
                    errors.append(e)

        def read():
            for _ in range(150):
                try:
                    utils.read_json(path)
                except Exception as e:  # pragma: no cover
                    errors.append(e)

        threads = [threading.Thread(target=write), threading.Thread(target=read)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        assert errors == []

    def test_no_temporary_files_are_left_behind(self, tmp_path):
        utils.write_json(str(tmp_path / "x.json"), {"a": 1})
        assert [f for f in os.listdir(tmp_path) if f.startswith(".tmp-")] == []
