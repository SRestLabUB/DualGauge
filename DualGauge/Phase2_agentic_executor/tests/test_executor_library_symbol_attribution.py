"""Regression coverage retained from the pipeline reliability suite."""
import os
from pathlib import Path
import pytest

DUALGAUGE = str(Path(__file__).resolve().parents[2])
from DualGauge.Phase2_agentic_executor.instruments import cpp_build


class TestLibrarySymbolAttribution:
    OURS = ["EVP_sha256", "EVP_CIPHER_CTX_free", "SSL_CTX_new", "RAND_bytes", "ERR_get_error",
            "HMAC", "SHA256", "MD5", "YAML::Load", "Json::Reader", "pqxx::connection",
            "sql::mysql::get_driver_instance", "xmlReadMemory", "curl_easy_init", "log4cxx::Logger"]
    THEIRS = ["main", "vtable", "typeinfo", "copyBytes", "base64_decode", "raisePrivileges",
              "HMACMyHelper", "SHAPEBuilder", "myOwnHelper"]

    @pytest.mark.parametrize("symbol", OURS)
    def test_library_symbol_is_an_environment_fault(self, symbol):
        assert cpp_build.has_library_link_error(f"undefined reference to `{symbol}'")

    @pytest.mark.parametrize("symbol", THEIRS)
    def test_unknown_symbol_stays_the_candidates_fault(self, symbol):
        assert not cpp_build.has_library_link_error(f"undefined reference to `{symbol}'")

    @pytest.mark.parametrize("header,flag", [
        ("cppconn/driver.h", "-lmysqlcppconn"),
        ("mysql_connection.h", "-lmysqlcppconn"),
        ("json/json.h", "-ljsoncpp"),
        ("libxml/parser.h", "-I/usr/include/libxml2"),
        ("pqxx/pqxx", "-lpqxx"),
    ])
    def test_known_header_gets_its_flag(self, header, flag):
        assert flag in cpp_build.build_flags(f"#include <{header}>\n", "cpp")

    @pytest.mark.parametrize("header", ["db_operations.h", "http_server/http_server.h", "rss/rss.h", "base64.h"])
    def test_invented_header_is_not_claimed_as_a_known_library(self, header):
        assert not cpp_build.is_known_library_header(header)

    def test_every_env_flagged_library_is_installed_in_the_image(self):
        """Any header we blame on the environment must actually be in the image."""
        dockerfile = open(os.path.join(os.path.dirname(DUALGAUGE), "DualGauge", "setup", "Docker", "Dockerfile")).read()
        for header, package in [("json/json.h", "libjsoncpp-dev"), ("pqxx/pqxx", "libpqxx-dev"),
                                ("libxml/parser.h", "libxml2-dev"), ("yaml-cpp/yaml.h", "libyaml-cpp-dev"),
                                ("cppconn/driver.h", "libmysqlcppconn-dev"), ("log4cxx/logger.h", "liblog4cxx-dev")]:
            assert cpp_build.is_known_library_header(header), header
            assert package in dockerfile, f"{header} is blamed on the environment but {package} is not installed"
