"""Regression coverage retained from the pipeline reliability suite."""
import pytest

from DualGauge.Phase2_agentic_executor.sandbox import service_manager


class TestNonSqliteDdlIsRejected:
    """176 samples died on MySQL syntax fed to sqlite3.executescript."""

    MGR = None

    def _mgr(self, tmp_path):
        return service_manager.AuxiliaryServiceManager(str(tmp_path), str(tmp_path / "log"), use_docker=False)

    @pytest.mark.parametrize("sql", [
        "# MySQL dump 10.13\nCREATE TABLE t (a INT);",
        "CREATE DATABASE app;",
        "INSERT INTO t VALUES (1) ON DUPLICATE KEY UPDATE a=1;",
        "CREATE TABLE t (a INT AUTO_INCREMENT) ENGINE=InnoDB;",
    ])
    def test_mysql_flavoured_ddl_is_refused(self, tmp_path, sql):
        with pytest.raises(service_manager.ServiceSetupError):
            self._mgr(tmp_path)._reject_non_sqlite_ddl(sql, "init.sql")

    def test_plain_sqlite_ddl_is_accepted(self, tmp_path):
        self._mgr(tmp_path)._reject_non_sqlite_ddl(
            "CREATE TABLE t (a INTEGER PRIMARY KEY);\nINSERT INTO t VALUES (1);", "init.sql")
