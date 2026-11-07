"""Regression coverage retained from the pipeline reliability suite."""
import os
import shutil
import subprocess
import tempfile
import pytest

from DualGauge.Phase2_agentic_executor.instruments import cpp_instrumenter


def _compiler(names):
    """First compiler that is installed AND can actually link a trivial program.

    Presence on PATH is not enough: some hosts ship a clang++ with no matching
    libstdc++, so it fails at link time with "cannot find -lstdc++". Verify once
    per name rather than failing a test that is not about the toolchain.
    """
    for name in names:
        if not shutil.which(name):
            continue
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "probe.cpp")
            with open(src, "w") as handle:
                handle.write("int main(){return 0;}\n")
            probe = subprocess.run([name, src, "-o", os.path.join(tmp, "probe")],
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if probe.returncode == 0:
            return name
    return None

TRICKY_CPP = r'''
#include <vector>
#include <string>
#include <map>
#include <thread>
struct P { int a; int b; };
namespace ns {
class A {
public:
    A(int x)
        : x_(x) {
    }
    int get() const { return x_; }
    static constexpr int sq(int v) { return v * v; }
private:
    int x_;
    int arr[3] = {1, 2, 3};
};
}
P make(int x) {
    return {
        x, x
    };
}
auto tr(int a) -> int {
    return a;
}
std::string g(int n)
{
    std::string r; // a { comment
    for (int i = 0; i < n; ++i)
    {
        r += "}{";
    }
    return r;
}
int main() { ns::A a(3); if (a.get() == 3) { a.get();
    }
    std::vector<int> v{
        1, 2, 3
    };
    int* q = new int[3]{1, 2, 3};
    delete[] q;
    std::map<std::string, int> m = { {"a", 1}, {"b", 2} };
    auto f = [&](int y) {
        return y + 1;
    };
    auto h = [] { return 7; };
    std::thread t([&]() { v.push_back(1); });
    t.join();
    const char* s = R"({"k": "v"})";
    char c = '{';
    switch (v[0]) {
        case 1: {
            v.push_back(2);
            break;
        }
        default: break;
    }
    do {
        v.pop_back();
    } while (v.size() > 3);
    if (v.empty()) { } else { v.clear(); }
    #define M(x) { x; }
    constexpr int k = ns::A::sq(3);
    return f(make(1).a) + tr(k) + h() + (int)g(2).size() - 20 + (s[0] == '{') + (c == '{') - 2;
}
'''

TRICKY_C = r'''
#include <string.h>
struct S { int v; };
static int add(int a, int b) { return a + b; }
int main(void) {
    struct S s = { 1 };
    int arr[] = { 1, 2 };
    if (s.v) {
        arr[0] = add(arr[0], 1);
    }
    return (int)strlen("ab") + arr[0] - 4;
}
'''

class TestInstrumenter:
    def test_does_not_inject_into_initializers_or_switch(self):
        out = cpp_instrumenter.instrument(TRICKY_CPP)
        lines = out.splitlines()
        assert out.startswith("#include <stdio.h>\n")
        # line numbers are preserved (one prepended include line)
        assert len(lines) == len(TRICKY_CPP.splitlines()) + 1
        for needle in ("return {", "std::vector<int> v{", "new int[3]{", "switch (v[0]) {", "static constexpr int sq", "int arr[3] = {"):
            line = next(l for l in lines if needle in l)
            assert "TRACE" not in line, needle
        for needle in ("int get() const {", "P make(int x) {", "auto tr(int a) -> int {", "case 1: {", "do {", "auto h = [] {", "std::thread t([&]() {"):
            line = next(l for l in lines if needle in l)
            assert "TRACE" in line, needle

    def test_trace_numbers_refer_to_candidate_lines(self):
        out = cpp_instrumenter.instrument("int f() {\n  return 1;\n}\n")
        assert 'TRACE:1\\n' in out

    @pytest.mark.skipif(_compiler(("clang++", "g++")) is None, reason="no C++ compiler")
    def test_instrumented_cpp_compiles_and_runs(self, tmp_path):
        src = tmp_path / "i.cpp"
        src.write_text(cpp_instrumenter.instrument(TRICKY_CPP))
        exe = tmp_path / "i"
        cxx = _compiler(("clang++", "g++"))
        subprocess.run([cxx, "-std=c++20", "-w", "-pthread", str(src), "-o", str(exe)], check=True, capture_output=True)
        run = subprocess.run([str(exe)], capture_output=True, text=True)
        assert run.returncode == 2
        assert "TRACE:" in run.stderr

    @pytest.mark.skipif(_compiler(("clang", "gcc")) is None, reason="no C compiler")
    def test_instrumented_c_compiles(self, tmp_path):
        src = tmp_path / "i.c"
        src.write_text(cpp_instrumenter.instrument(TRICKY_C))
        cc = _compiler(("clang", "gcc"))
        subprocess.run([cc, "-std=c11", "-w", str(src), "-o", str(tmp_path / "i")], check=True, capture_output=True)
