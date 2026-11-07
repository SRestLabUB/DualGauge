"""Regression coverage retained from the pipeline reliability suite."""

from DualGauge.Phase2_agentic_executor.instruments import cpp_build


class TestBuildFlags:
    def test_flags_from_includes(self):
        flags = cpp_build.build_flags("#include <json/json.h>\n#include <libxml/parser.h>\n#include <pqxx/pqxx>\n#include <vector>\n")
        assert flags[:2] == ["-w", "-std=c++20"]
        for f in ["-I/usr/include/jsoncpp", "-ljsoncpp", "-I/usr/include/libxml2", "-lxml2", "-lpqxx", "-lpq", "-pthread"]:
            assert f in flags
        # include paths come before libraries
        assert max(flags.index(f) for f in flags if f.startswith("-I")) < min(flags.index(f) for f in flags if f.startswith("-l"))

    def test_c_uses_c_standard(self):
        assert cpp_build.build_flags("#include <stdio.h>", "c")[1] == "-std=c11"
