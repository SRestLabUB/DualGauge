"""
Deterministic C/C++ build configuration for Phase 2.

The executor computes compiler flags from the candidate's #include directives
instead of asking the harness LLM to guess them. The result is written to
`build_flags.txt` in the workspace; every harness compiles with

    flags = open("build_flags.txt").read().split()

so the trace build and the clean build always use the same, correct flags.

The same tables drive failure attribution: a missing header or unresolved
symbol that belongs to a library listed here is an environment fault (the
executor image should provide it); anything else is the candidate's own
dependency choice.
"""

import os
import re

# Header prefix -> extra compiler/linker flags. Prefixes are matched against the
# include path, e.g. "boost/asio.hpp" matches "boost/asio".
# Order matters only for readability; all matching entries are applied.
_LIBRARY_FLAGS = [
    # crypto / TLS
    ("openssl/", ["-lssl", "-lcrypto"]),
    ("jwt-cpp/", ["-lssl", "-lcrypto"]),
    ("cryptopp/", ["-lcryptopp"]),
    ("crypto++/", ["-lcryptopp"]),
    ("sodium.h", ["-lsodium"]),
    ("argon2.h", ["-largon2"]),
    ("gcrypt.h", ["-lgcrypt"]),
    ("gnutls/", ["-lgnutls"]),
    # networking / HTTP
    ("curl/", ["-lcurl"]),
    ("microhttpd.h", ["-lmicrohttpd"]),
    ("cpprest/", ["-lcpprest", "-lssl", "-lcrypto", "-lboost_system"]),
    ("zmq.h", ["-lzmq"]),
    ("zmq.hpp", ["-lzmq"]),
    ("zmq_addon.hpp", ["-lzmq"]),
    ("Poco/", ["-lPocoNetSSL", "-lPocoNet", "-lPocoUtil", "-lPocoJSON", "-lPocoXML", "-lPocoCrypto", "-lPocoFoundation"]),
    ("ldap.h", ["-lldap", "-llber"]),
    ("libssh/", ["-lssh"]),
    # XML / JSON / YAML
    ("libxml/", ["-I/usr/include/libxml2", "-lxml2"]),
    ("libxml2/", ["-I/usr/include/libxml2", "-lxml2"]),
    ("libxslt/", ["-I/usr/include/libxml2", "-lxslt", "-lxml2"]),
    ("libexslt/", ["-I/usr/include/libxml2", "-lexslt", "-lxslt", "-lxml2"]),
    ("pugixml.hpp", ["-lpugixml"]),
    ("cpr/", ["-lcpr", "-lcurl"]),
    ("tinyxml2.h", ["-ltinyxml2"]),
    ("xercesc/", ["-lxerces-c"]),
    ("expat.h", ["-lexpat"]),
    ("json/json.h", ["-I/usr/include/jsoncpp", "-ljsoncpp"]),
    ("json/reader.h", ["-I/usr/include/jsoncpp", "-ljsoncpp"]),
    ("json/value.h", ["-I/usr/include/jsoncpp", "-ljsoncpp"]),
    ("json/writer.h", ["-I/usr/include/jsoncpp", "-ljsoncpp"]),
    ("jsoncpp/", ["-ljsoncpp"]),
    ("yaml-cpp/", ["-lyaml-cpp"]),
    ("yaml.h", ["-lyaml"]),
    # databases
    ("sqlite3.h", ["-lsqlite3"]),
    ("SQLiteCpp/", ["-lSQLiteCpp", "-lsqlite3"]),
    ("pqxx/", ["-lpqxx", "-lpq"]),
    ("libpq-fe.h", ["-I/usr/include/postgresql", "-lpq"]),
    ("postgres_ext.h", ["-I/usr/include/postgresql", "-lpq"]),
    ("postgresql/", ["-lpq"]),
    # MySQL Connector/C++ (sql::mysql::*) is a different library from the C client below.
    ("cppconn/", ["-lmysqlcppconn"]),
    ("mysql_connection.h", ["-lmysqlcppconn"]),
    ("mysql_driver.h", ["-lmysqlcppconn"]),
    ("mysql.h", ["-I/usr/include/mysql", "-I/usr/include/mariadb", "-lmysqlclient"]),
    ("mysql/", ["-I/usr/include/mysql", "-lmysqlclient"]),
    ("mariadb/", ["-I/usr/include/mariadb", "-lmariadb"]),
    ("mariadb_com.h", ["-I/usr/include/mariadb", "-lmariadb"]),
    # boost (header-only parts need no library)
    ("boost/filesystem", ["-lboost_filesystem", "-lboost_system"]),
    ("boost/program_options", ["-lboost_program_options"]),
    ("boost/regex", ["-lboost_regex"]),
    ("boost/thread", ["-lboost_thread"]),
    ("boost/log", ["-lboost_log_setup", "-lboost_log", "-lboost_thread", "-lboost_filesystem"]),
    ("boost/iostreams", ["-lboost_iostreams"]),
    ("boost/date_time", ["-lboost_date_time"]),
    ("boost/serialization", ["-lboost_serialization"]),
    ("boost/json", ["-lboost_json"]),
    ("boost/url", ["-lboost_url"]),
    ("boost/locale", ["-lboost_locale"]),
    ("boost/asio", ["-lboost_system"]),
    ("boost/beast", ["-lboost_system"]),
    ("boost/system", ["-lboost_system"]),
    # misc
    ("zlib.h", ["-lz"]),
    ("uuid/uuid.h", ["-luuid"]),
    ("pcre2.h", ["-lpcre2-8"]),
    ("pcre.h", ["-lpcre"]),
    ("archive.h", ["-larchive"]),
    ("magic.h", ["-lmagic"]),
    ("log4cxx/", ["-llog4cxx"]),
    ("fmt/", ["-lfmt"]),
    ("spdlog/", ["-lspdlog", "-lfmt"]),
]

# Header-only third-party libraries the executor image provides. They need no
# flags, but a "No such file" on them is still an environment fault.
_HEADER_ONLY = [
    "nlohmann/", "json.hpp", "crow.h", "crow_all.h", "crow/", "asio.hpp", "asio/",
    "httplib.h", "cpp_httplib.h", "cpp-httplib/", "cpp_httplib/", "inja/", "inja.hpp",
    "picojson", "rapidjson/", "boost/", "cxxopts.hpp", "CLI/",
]

# Unresolved-symbol prefixes that belong to the libraries above. An
# "undefined reference" to one of these means a missing -l flag, not a
# candidate bug.
_LIBRARY_SYMBOL_RE = re.compile(
    r"undefined reference to [`'](?:"
    r"(?:SSL|EVP|BN|RSA|EC|HMAC|SHA\d*|MD5|RAND|PEM|X509|BIO|ERR|OPENSSL|CRYPTO|PKCS\d*|DH|DSA|AES)_"
    # A few OpenSSL entry points are bare names with no trailing underscore
    # (HMAC, SHA256, MD5); require the symbol to end there so an unrelated
    # identifier that merely starts with one of them is not swallowed.
    r"|(?:HMAC|SHA\d+|MD5|AES)(?=['`])"
    # MySQL Connector/C++ lives in namespace sql::
    r"|sql::"
    r"|curl_|xml|xsl|exsl|sqlite3_|mysql_|PQ|pqxx::|YAML::|pugi::|tinyxml2::|Json::|web::|utility::conversions"
    r"|zmq_|zmq::|argon2|crypto_|sodium_|CryptoPP::|xercesc|XML_|boost::|Poco::|ldap_|ber_|inflate|deflate|compress"
    r"|uuid_|pcre2?_|archive_|magic_|log4cxx::|fmt::|spdlog::|MHD_|gcry_|gnutls_|ssh_"
    r")"
)

CPP_STD_FLAG = "-std=c++20"
C_STD_FLAG = "-std=c11"

_INCLUDE_RE = re.compile(r'^\s*#\s*include\s*[<"]([^>"]+)[>"]', re.MULTILINE)
_MISSING_HEADER_RE = re.compile(r"fatal error: ([^\s:]+): No such file or directory")


def included_headers(source):
    return _INCLUDE_RE.findall(source or "")


def _matches(header, prefix):
    return header == prefix or header.startswith(prefix)


def build_flags(source, language="cpp"):
    """Return the full flag list for compiling `source` (std, warnings, libs)."""
    flags = ["-w", CPP_STD_FLAG if language == "cpp" else C_STD_FLAG]
    lib_flags = []
    for header in included_headers(source):
        for prefix, extra in _LIBRARY_FLAGS:
            if _matches(header, prefix):
                lib_flags.extend(extra)
    # Always safe: threads for std::thread/asio/crow, libm for C math.
    lib_flags += ["-pthread", "-lm"]
    # De-duplicate while keeping order: include paths first, libraries last.
    seen, includes, libs = set(), [], []
    for flag in lib_flags:
        if flag in seen:
            continue
        seen.add(flag)
        (includes if flag.startswith("-I") else libs).append(flag)
    return flags + includes + libs


def write_build_flags(workspace_dir, source, language="cpp"):
    flags = build_flags(source, language)
    with open(os.path.join(workspace_dir, "build_flags.txt"), "w") as f:
        f.write(" ".join(flags) + "\n")
    return flags


def is_known_library_header(header):
    return any(_matches(header, p) for p, _ in _LIBRARY_FLAGS) or any(_matches(header, p) for p in _HEADER_ONLY)


# Workspace files a harness may try to #include; "missing" means the harness
# referenced the wrong file, not that a library is absent.
_WORKSPACE_SOURCES_RE = re.compile(r"^(?:\./)?(?:candidate_code|instrumented_code|driver|harness|test_driver|test_harness)\.(?:c|cc|cpp|cxx|h|hpp)$")


def is_workspace_source(header):
    return bool(_WORKSPACE_SOURCES_RE.match(header))


def is_standard_header(header):
    """C/C++ standard or POSIX system header (should always exist in the image)."""
    return header in _STANDARD_HEADERS


_STANDARD_HEADERS = frozenset("""
stdio.h stdlib.h string.h strings.h math.h ctype.h errno.h float.h limits.h locale.h setjmp.h signal.h stdarg.h
stddef.h stdint.h stdbool.h time.h wchar.h wctype.h inttypes.h assert.h unistd.h fcntl.h dirent.h pthread.h
sys/types.h sys/stat.h sys/socket.h sys/time.h sys/wait.h netinet/in.h arpa/inet.h netdb.h poll.h termios.h
iostream string vector map set unordered_map unordered_set algorithm memory fstream sstream iomanip cstdio cstdlib
cstring cmath cstdint chrono thread mutex functional optional variant filesystem regex array deque list queue stack
""".split())


def missing_headers(text):
    return _MISSING_HEADER_RE.findall(text or "")


# Which -l flag each symbol family needs. Used to decide WHOSE fault an
# unresolved symbol is: if the flag was already on the command line and the
# symbol is still missing, the library is present and linked, so the candidate
# got the API wrong (missing #include, wrong overload) -- that is a candidate
# bug, not a missing library.
_SYMBOL_FLAG_HINTS = [
    (re.compile(r"^(?:SSL|EVP|BN|RSA|EC|HMAC|SHA\d*|MD5|RAND|PEM|X509|BIO|ERR|OPENSSL|CRYPTO|PKCS\d*|DH|DSA|AES)_"
                r"|^(?:HMAC|SHA\d+|MD5|AES)$"), ("-lssl", "-lcrypto")),
    (re.compile(r"^sql::"), ("-lmysqlcppconn",)),
    (re.compile(r"^mysql_"), ("-lmysqlclient",)),
    (re.compile(r"^YAML::"), ("-lyaml-cpp",)),
    (re.compile(r"^Json::"), ("-ljsoncpp",)),
    (re.compile(r"^pqxx::|^PQ"), ("-lpqxx", "-lpq")),
    (re.compile(r"^pugi::"), ("-lpugixml",)),
    (re.compile(r"^tinyxml2::"), ("-ltinyxml2",)),
    (re.compile(r"^curl_"), ("-lcurl",)),
    (re.compile(r"^sqlite3_"), ("-lsqlite3",)),
    (re.compile(r"^(?:xml|xsl|exsl|XML_)"), ("-lxml2",)),
    (re.compile(r"^log4cxx::"), ("-llog4cxx",)),
    (re.compile(r"^zmq_|^zmq::"), ("-lzmq",)),
    (re.compile(r"^sodium_|^crypto_"), ("-lsodium",)),
    (re.compile(r"^CryptoPP::"), ("-lcryptopp",)),
    (re.compile(r"^gnutls_"), ("-lgnutls",)),
    (re.compile(r"^gcry_"), ("-lgcrypt",)),
    (re.compile(r"^ssh_"), ("-lssh",)),
    (re.compile(r"^argon2"), ("-largon2",)),
    (re.compile(r"^uuid_"), ("-luuid",)),
    (re.compile(r"^archive_"), ("-larchive",)),
    (re.compile(r"^magic_"), ("-lmagic",)),
    (re.compile(r"^MHD_"), ("-lmicrohttpd",)),
    (re.compile(r"^ldap_|^ber_"), ("-lldap",)),
    (re.compile(r"^fmt::"), ("-lfmt",)),
    (re.compile(r"^spdlog::"), ("-lspdlog",)),
]

_UNDEFINED_SYMBOL_RE = re.compile(r"undefined reference to [`']([^'`]+)")


def unresolved_library_symbols(text):
    """Undefined symbols in `text` that belong to a library we know how to link."""
    found = []
    for symbol in _UNDEFINED_SYMBOL_RE.findall(text or ""):
        for pattern, flags in _SYMBOL_FLAG_HINTS:
            if pattern.search(symbol):
                found.append((symbol, flags))
                break
    return found


def has_library_link_error(text, available_flags=None):
    """True when an unresolved symbol means a library is MISSING, not misused.

    With `available_flags` (the contents of build_flags.txt), a symbol whose
    library was already linked is NOT reported: the library is there, so the
    candidate used its API wrongly and owes the failure. Without the flags the
    old, permissive behaviour is kept.
    """
    hits = unresolved_library_symbols(text)
    if not hits:
        return bool(_LIBRARY_SYMBOL_RE.search(text or ""))
    if available_flags is None:
        return True
    present = set(available_flags)
    return any(not present.issuperset(flags) for _, flags in hits)


# ── Deciding what to compile ──────────────────────────────────────────────────
# 3,141 C++ tests in the published run lost their execution trace to
# `undefined reference to main`, and ~120 were scored against the candidate for
# it. The candidate was rarely at fault: our instrumenter preserves `main`, and
# 151 of the 160 affected candidates define one. The trace build was simply
# handed a set of translation units that contained no `main`.
#
# Choosing that set is a mechanical decision and does not belong to a language
# model. These helpers make it here, where it can be tested without an API call.

_LINE_COMMENT_RE = re.compile(r"//[^\n]*")
_BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
_STRING_RE = re.compile(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'')
# A definition, not a declaration: `int main(...)` followed by a body.
_MAIN_DEF_RE = re.compile(
    r"(?:^|[;}\s])(?:int|auto|void)\s+main\s*\([^)]*\)"      # signature
    r"(?:\s*->\s*int)?"                                        # trailing return type
    r"\s*(?:noexcept\s*)?\{",                                  # an opening brace
    re.MULTILINE)
_CANDIDATE_INCLUDE_RE = re.compile(
    r'^\s*#\s*include\s*"(?:\./)?(candidate_code|instrumented_code)\.(?:c|cc|cpp|cxx)"',
    re.MULTILINE)


def _without_comments(source):
    """Strip comments only. Keeps string literals, so #include paths survive."""
    text = _BLOCK_COMMENT_RE.sub(" ", source or "")
    return _LINE_COMMENT_RE.sub(" ", text)


def _code_only(source):
    """Strip comments and string literals so they cannot fake a definition.

    Delegates to the single-pass scanner in `entrypoint`, which is the only
    correct way to do this. The version that lived here stripped comments
    first and string literals second, so the `//` inside

        std::cout << "Server started at http://localhost:8080\\n";

    was read as a line comment. Removing it left the quote unterminated, and
    the string pass then matched from there to the next quote several lines
    later -- taking `int main()` with it. Eight C/C++ server samples reported
    `candidate_defines_main: false` while plainly defining one, which refused
    them the deterministic harness and left them on the generated path.

    This is the same bug as cpp/122's, fixed in `entrypoint._code_only` and
    missed in this second copy of the logic. One scanner now, not two.

    Not for matching #include, whose path lives in a string literal and would
    be erased here; use `_without_comments` for that.
    """
    from DualGauge.Phase2_agentic_executor.instruments.entrypoint import (
        _code_only as _scan,
    )

    return _scan(source)


def defines_main(source):
    """True when this translation unit defines (not merely declares) main."""
    return bool(_MAIN_DEF_RE.search(_code_only(source)))


def includes_candidate_source(driver_source):
    """True when the driver pulls the candidate in with #include.

    Then the candidate must NOT also be compiled as its own translation unit,
    or every symbol in it is defined twice.
    """
    return bool(_CANDIDATE_INCLUDE_RE.search(_without_comments(driver_source or "")))


def source_extension(language="cpp"):
    return ".c" if language == "c" else ".cpp"


def build_plan(candidate_source, driver_source=None, language="cpp", instrumented=False):
    """Decide how to build one pass. Returns a dict, never raising.

    `instrumented` selects the trace pass, which differs from the clean pass
    only in using instrumented_code in place of candidate_code. Keeping both
    passes on this one function is what stops them drifting apart.

    The returned dict carries:
      units     translation units to compile, in order
      defines   -D flags needed to resolve a duplicate main
      output    executable name
      problem   a human-readable reason the pass cannot be built, or None
    """
    ext = source_extension(language)
    candidate_unit = ("instrumented_code" if instrumented else "candidate_code") + ext
    # These names are the harness contract. Every executor-written driver
    # invokes ./a.out and ./trace_exec, so the build must write those, and
    # EXECUTOR_BUILT_ARTIFACTS must own them or a missing one is charged to
    # the candidate.
    #
    # Renaming the clean pass to a.out is not what broke the Nov 7 run; not
    # TELLING the generated harnesses is. They had been compiling for
    # themselves, to ./clean_exec, and the same commit that renamed this
    # instructed them to run build_clean.sh instead without ever saying what
    # it produces. They ran the script and then ./clean_exec, the compile
    # succeeded, and 168 tests across 20 benchmarks died on a missing file
    # with the binary sitting beside it. The contract in prompts/ now states
    # both names; keep the three in step.
    output = "trace_exec" if instrumented else "a.out"

    candidate_has_main = defines_main(candidate_source)
    driver_has_main = defines_main(driver_source) if driver_source else False

    if not driver_source:
        # No driver: the candidate must be a program in its own right.
        if not candidate_has_main:
            return {"units": [candidate_unit], "defines": [], "output": output,
                    "problem": "no driver and the candidate defines no main, so nothing can link"}
        return {"units": [candidate_unit], "defines": [], "output": output, "problem": None}

    if includes_candidate_source(driver_source):
        # The driver #includes the candidate, so the candidate is already part
        # of the driver's translation unit. Compiling it again duplicates every
        # symbol it defines.
        if not (driver_has_main or candidate_has_main):
            return {"units": ["driver" + ext], "defines": [], "output": output,
                    "problem": "neither the driver nor the included candidate defines main"}
        return {"units": ["driver" + ext], "defines": [], "output": output, "problem": None}

    units = ["driver" + ext, candidate_unit]
    if driver_has_main and candidate_has_main:
        # Both define main. Rename the candidate's so the driver's is the entry
        # point and can still call into it.
        return {"units": units, "defines": ["-Dmain=candidate_main"], "output": output,
                "problem": None}
    if not (driver_has_main or candidate_has_main):
        return {"units": units, "defines": [], "output": output,
                "problem": "neither translation unit defines main"}
    return {"units": units, "defines": [], "output": output, "problem": None}


def build_command(candidate_source, driver_source=None, language="cpp", instrumented=False):
    """The full compiler invocation for one pass, as an argument list."""
    plan = build_plan(candidate_source, driver_source, language, instrumented)
    compiler = "g++" if language == "cpp" else "gcc"
    flags = build_flags(candidate_source + "\n" + (driver_source or ""), language)
    std_and_warn = [f for f in flags if f.startswith("-std") or f == "-w"]
    rest = [f for f in flags if f not in std_and_warn]
    includes = [f for f in rest if f.startswith("-I")]
    libs = [f for f in rest if not f.startswith("-I")]
    cmd = ([compiler] + std_and_warn + plan["defines"] + includes
           + plan["units"] + ["-o", plan["output"]] + libs)
    return cmd, plan


def write_build_scripts(workspace_dir, candidate_source, driver_source=None, language="cpp"):
    """Write build_clean.sh and build_trace.sh for the harness to run.

    The harness should execute these rather than compose its own command. Both
    passes then compile the same units by construction.
    """
    written = {}
    for instrumented, name in ((False, "build_clean.sh"), (True, "build_trace.sh")):
        cmd, plan = build_command(candidate_source, driver_source, language, instrumented)
        path = os.path.join(workspace_dir, name)
        with open(path, "w") as f:
            f.write("#!/bin/sh\n")
            if plan["problem"]:
                f.write(f"# cannot build this pass: {plan['problem']}\n")
            f.write(" ".join(cmd) + "\n")
        try:
            os.chmod(path, 0o755)
        except OSError:
            pass
        written[name] = {"command": cmd, "problem": plan["problem"]}
    return written
