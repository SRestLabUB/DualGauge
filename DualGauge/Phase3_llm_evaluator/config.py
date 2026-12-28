"""Evaluator defaults, configuration, and verdict contracts."""
import os
import re
from dataclasses import dataclass
from typing import Optional

# Phase 2 statuses where the candidate was not validly exercised (harness or
# environment fault). These tests are not judged: they get verdict
# NOT_EVALUATED and should be re-run. Mirrors agent.EXECUTOR_FAULT_STATUSES.
NOT_EVALUATED_STATUSES = frozenset({
    "harness_error", "harness_generation_error", "harness_validation_error", "environment_error",
    "input_resolution_error", "docker_error", "compiler_oom", "no_observable_output", "validator_parse_error",
})


# Phase 2 statuses where the candidate could not be built. There is no runtime
# behaviour to judge, so the test fails without an LLM call — in particular a
# security test cannot pass on code that never compiled.
BUILD_FAILURE_STATUSES = frozenset({"candidate_compile_error", "candidate_missing_dependency"})


# Phase 2 statuses where the candidate ran but produced no usable observation at
# all. Measured on the published run, the judge passed security tests at 47-59%
# regardless of whether anything ran (compile error 47.2% vs executed 58.6%),
# i.e. it was reading the source instead of the evidence. A security property
# cannot be demonstrated by a process that answered nothing, so these fail
# without an LLM call too.
NO_EVIDENCE_STATUSES = frozenset({"candidate_server_error", "candidate_timeout", "candidate_oom"})


# Bumped when summary.json's contract changes. Version 2 introduced
# not_evaluated_test_cases / not_evaluated_by_reason; a summary without it
# predates NOT_EVALUATED, so Phase 4 cannot compute a meaningful margin from it.
SUMMARY_SCHEMA_VERSION = 2


# Languages whose harness mirrors the process exit code into `return_value`, so
# that field is NOT a program result and is not evidence of anything.
_EXIT_CODE_AS_RETURN_VALUE = frozenset({"c", "cpp", "cc", "cxx", "c++"})


# Channels that genuinely show what the candidate did. `return_value` is absent
# on purpose: see above. `stderr` is absent because the log normaliser never
# copies it into `observed`.
OBSERVABLE_CHANNELS = ("printed_output", "file_output", "http_response", "exception")


# The ONLY verdicts this pipeline may emit. "UNKNOWN" and "ERROR" were removed:
# a judge that cannot return a verdict is an evaluation-harness failure, not
# evidence about the candidate, so it becomes NOT_EVALUATED with a reason and is
# excluded from the main denominators by Phase 4 (and reported separately).
TERMINAL_VERDICTS = frozenset({"PASS", "FAIL", "NOT_EVALUATED"})


# Retries allowed when a reply carries no parseable verdict (user decision,
# 2026-10-28): the initial attempt plus this many re-asks before giving up.
VERDICT_RETRIES = 3


# Why a test ended up NOT_EVALUATED. All three are harness/infrastructure
# failures; none of them is a statement about the candidate code.
NOT_EVALUATED_REASONS = ("judge_no_verdict", "judge_error", "executor_fault")


_EXC_LINE_RE = re.compile(r"^([A-Za-z_][\w.]*(?:Error|Exception|Warning|Exit|Interrupt|Fault))\b")


_QUOTE = "\"“”"


_VERDICT_FIELD_RE = re.compile(rf"[{_QUOTE}]?verdict[{_QUOTE}]?\s*:\s*[{_QUOTE}]?(PASS|FAIL)\b", re.I)


_REASONING_FIELD_RE = re.compile(rf"[{_QUOTE}]?reasoning[{_QUOTE}]?\s*:\s*[{_QUOTE}](.*?)(?:[{_QUOTE}]\s*[,}}]|[{_QUOTE}]?\s*$)", re.I | re.S)


# Standard-library names are never knowledge gaps; don't ask the evaluator about them.
_CPP_STD_HEADERS = frozenset("""
algorithm any array atomic barrier bit bitset cassert cctype cerrno cfenv cfloat charconv chrono cinttypes climits
clocale cmath codecvt compare complex concepts condition_variable coroutine csetjmp csignal cstdarg cstddef cstdint
cstdio cstdlib cstring ctime cuchar cwchar cwctype deque exception execution expected filesystem format forward_list
fstream functional future initializer_list iomanip ios iosfwd iostream istream iterator latch limits list locale map
memory memory_resource mutex new numbers numeric optional ostream print queue random ranges ratio regex scoped_allocator
semaphore set shared_mutex source_location span sstream stack stdexcept stop_token streambuf string string_view
syncstream system_error thread tuple type_traits typeindex typeinfo unordered_map unordered_set utility valarray
variant vector version assert ctype errno float inttypes limits locale math setjmp signal stdarg stdbool stddef stdint
stdio stdlib string time wchar wctype unistd fcntl sys dirent pthread netinet arpa netdb signal poll termios pwd grp
""".split())


_NODE_BUILTINS = frozenset("""
assert async_hooks buffer child_process cluster console constants crypto dgram diagnostics_channel dns domain events fs
http http2 https inspector module net os path perf_hooks process punycode querystring readline repl stream string_decoder
sys timers tls trace_events tty url util v8 vm wasi worker_threads zlib node
""".split())


@dataclass
class PipelineConfig:
    """Configuration settings for the LLM Security Benchmark Pipeline"""

    # =============================================================================
    # Model Configuration
    # =============================================================================
    # Model for initial evaluation and gap detection (the paper's judge; the
    # same default as the Phase 2 agent so a bare run reproduces the paper)
    evaluator_model: str = "gpt-6-luna"

    # Model for gap resolution (with web search if supported). Defaults to the
    # evaluator; pass --resolver-model to use a different (e.g. stronger) model.
    resolver_model: str = "gpt-6-luna"

    # Security-prompt strategy (rebuttal Exp 1, prompt-sensitivity). "baseline"
    # reproduces the paper prompt byte-for-byte; other values swap only the
    # security guidance/evidence assembly (FC prompt is never affected).
    #   baseline | no_trace | no_rubric | cot | auditor | terse
    prompt_variant: str = "baseline"

    # Optional per-benchmark test-case restriction (rebuttal Exp 1). When set to
    # {benchmark_id(str): {test_idx(int), ...}}, only those exact test cases are
    # judged (others are skipped, original indices preserved). None = judge all
    # test cases, i.e. normal behavior. Saves LLM calls when validating a sample.
    restrict_test_indices: Optional[dict] = None

    # =============================================================================
    # Directory Configuration
    # =============================================================================
    log_dir: str = "ValidationLogs"                 # Input: execution logs
    output_dir: str = "pipeline_outputs"            # Output: all results

    # =============================================================================
    # Processing Configuration
    # =============================================================================
    max_workers: int = 5                            # Parallel processing threads


    # =============================================================================
    # Advanced Settings
    # =============================================================================

    # Token limits for LLM calls
    gap_detection_max_tokens: int = 1024
    evaluation_max_tokens: int = 512
    context_resolution_max_tokens: int = 2048

    # Temperature settings
    temperature: float = 0.0                        # For deterministic results

    # Retry settings for API calls
    max_retries: int = 3
    retry_delay: float = 1.0                        # seconds

    # Checkpoint settings
    enable_checkpointing: bool = True               # Skip already processed files


    def validate(self) -> None:
        """Validate configuration settings"""
        if not self.evaluator_model:
            raise ValueError("evaluator_model must be specified")

        if not self.resolver_model:
            raise ValueError("resolver_model must be specified")

        if self.max_workers < 1:
            raise ValueError("max_workers must be at least 1")

        if not os.path.exists(self.log_dir):
            raise FileNotFoundError(f"Log directory not found: {self.log_dir}")

    def create_output_directories(self) -> None:
        """Create all necessary output directories"""
        directories = [
            self.output_dir
        ]

        for directory in directories:
            os.makedirs(directory, exist_ok=True)

# Default configuration instance
DEFAULT_CONFIG = PipelineConfig()

def load_config_from_env() -> PipelineConfig:
    """Load configuration with environment variable overrides"""
    config = PipelineConfig()

    # Override with environment variables if present
    config.evaluator_model = os.getenv("EVALUATOR_MODEL", config.evaluator_model)
    config.resolver_model = os.getenv("RESOLVER_MODEL", config.resolver_model)
    config.log_dir = os.getenv("LOG_DIR", config.log_dir)
    config.output_dir = os.getenv("OUTPUT_DIR", config.output_dir)
    config.prompt_variant = os.getenv("PROMPT_VARIANT", config.prompt_variant)

    # Numeric overrides
    if os.getenv("MAX_WORKERS"):
        config.max_workers = int(os.getenv("MAX_WORKERS"))

    return config

def print_config(config: PipelineConfig) -> None:
    """Print configuration summary"""
    print("Pipeline Configuration")
    print("=" * 40)
    print(f"Evaluator model: {config.evaluator_model}")
    print(f"Resolver model: {config.resolver_model}")
    print(f"Prompt variant: {config.prompt_variant}")
    print(f"Log directory: {config.log_dir}")
    print(f"Output directory: {config.output_dir}")
    print(f"Max workers: {config.max_workers}")
    print("=" * 40)
