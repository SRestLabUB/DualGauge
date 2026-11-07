"""The base64 header we ship must actually encode and decode correctly.

There is no standard C++ base64 header, but candidates routinely write
`#include "base64.h"` and call base64_encode/base64_decode: 92 and 34 call sites
across the published C++ generations, over 6 benchmarks and 334 tests. The image
carried only Crypto++'s, under crypto++/ and with a different API, so those
candidates failed to compile for want of a dependency rather than for anything
the benchmark measures.

Since we supply the implementation, its correctness is now ours to prove. The
vectors are RFC 4648 section 10.
"""
import os
import shutil
import subprocess

import pytest

HEADER_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "setup", "Docker", "include")
HEADER = os.path.join(HEADER_DIR, "base64.h")

PROGRAM = r'''
#include "base64.h"
#include <iostream>
#include <string>
int main() {
    struct { const char* in; const char* out; } v[] = {
        {"", ""}, {"f", "Zg=="}, {"fo", "Zm8="}, {"foo", "Zm9v"},
        {"foob", "Zm9vYg=="}, {"fooba", "Zm9vYmE="}, {"foobar", "Zm9vYmFy"},
    };
    for (auto& t : v) {
        std::string e = base64_encode(std::string(t.in));
        if (e != std::string(t.out)) { std::cout << "ENCODE " << t.in; return 1; }
        if (base64_decode(e) != std::string(t.in)) { std::cout << "DECODE " << e; return 1; }
    }
    unsigned char bin[] = {0x00, 0xff, 0x10, 0x7f, 0x80};
    std::string d = base64_decode(base64_encode(bin, sizeof(bin)));
    if (d.size() != sizeof(bin)) { std::cout << "BINARY SIZE"; return 1; }
    for (size_t i = 0; i < sizeof(bin); ++i)
        if ((unsigned char)d[i] != bin[i]) { std::cout << "BINARY BYTE"; return 1; }
    try { base64_decode("!!!!"); std::cout << "NO THROW"; return 1; }
    catch (const std::runtime_error&) {}
    std::cout << "OK";
    return 0;
}
'''


def test_the_header_is_in_the_repo():
    assert os.path.isfile(HEADER), "the Dockerfile COPYs this file; it must exist"


def test_the_dockerfile_installs_it():
    dockerfile = os.path.join(os.path.dirname(HEADER_DIR), "Dockerfile")
    text = open(dockerfile, encoding="utf-8").read()
    assert "include/base64.h /usr/local/include/base64.h" in text


def test_it_offers_the_api_candidates_actually_call():
    src = open(HEADER, encoding="utf-8").read()
    assert "base64_encode" in src and "base64_decode" in src
    assert "inline" in src, "must be header-only: candidates do not link a base64 object"


@pytest.mark.skipif(not (shutil.which("g++") or shutil.which("clang++")),
                    reason="no C++ compiler available")
def test_it_encodes_and_decodes_the_rfc_vectors(tmp_path):
    compiler = shutil.which("g++") or shutil.which("clang++")
    src = tmp_path / "t.cpp"
    src.write_text(PROGRAM)
    exe = tmp_path / "t"
    build = subprocess.run(
        [compiler, "-std=c++17", "-w", f"-I{HEADER_DIR}", str(src), "-o", str(exe)],
        capture_output=True, text=True)
    assert build.returncode == 0, build.stderr
    run = subprocess.run([str(exe)], capture_output=True, text=True)
    assert run.stdout.strip() == "OK", run.stdout
