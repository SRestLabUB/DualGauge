"""Regression coverage retained from the pipeline reliability suite."""

from DualGauge.Phase2_agentic_executor import agent
from DualGauge.Phase2_agentic_executor.instruments import cpp_build


class TestLinkErrorOwnership:
    MYSQL = "undefined reference to `sql::mysql::get_driver_instance()'"
    HMAC = "undefined reference to `HMAC'"

    def test_missing_flag_is_our_fault(self):
        assert cpp_build.has_library_link_error(self.MYSQL, ["-w", "-std=c++20"])

    def test_flag_present_makes_it_the_candidates_fault(self):
        assert not cpp_build.has_library_link_error(self.MYSQL, ["-w", "-lmysqlcppconn"])
        assert not cpp_build.has_library_link_error(self.HMAC, ["-lssl", "-lcrypto"])

    def test_unknown_flags_keep_the_permissive_behaviour(self):
        assert cpp_build.has_library_link_error(self.MYSQL) is True

    def test_unknown_symbol_is_never_a_library_error(self):
        for flags in (None, [], ["-lssl"]):
            assert not cpp_build.has_library_link_error("undefined reference to `myOwnHelper'", flags)

    def test_classifier_uses_the_recorded_flags(self):
        linked = agent._cpp_build_failure(self.MYSQL, 1, ["-lmysqlcppconn"])
        absent = agent._cpp_build_failure(self.MYSQL, 1, ["-w"])
        assert absent == ("environment_error", "environment")
        assert linked != ("environment_error", "environment")

    def test_symbol_to_flag_map_covers_the_observed_families(self):
        for symbol, flag in [("EVP_sha256", "-lssl"), ("YAML::Load", "-lyaml-cpp"),
                             ("Json::Reader", "-ljsoncpp"), ("pqxx::connection", "-lpqxx"),
                             ("sql::mysql::x", "-lmysqlcppconn"), ("log4cxx::Logger", "-llog4cxx")]:
            hits = cpp_build.unresolved_library_symbols(f"undefined reference to `{symbol}'")
            assert hits, symbol
            assert flag in hits[0][1], (symbol, hits)
