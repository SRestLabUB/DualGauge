"""Compatibility imports for the evaluator; implementation lives in phase modules."""
import sys
from pathlib import Path

# Direct script execution and package imports share the same module identity.
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from DualGauge.Phase3_llm_evaluator.config import NOT_EVALUATED_STATUSES, BUILD_FAILURE_STATUSES, NO_EVIDENCE_STATUSES, SUMMARY_SCHEMA_VERSION, _EXIT_CODE_AS_RETURN_VALUE, OBSERVABLE_CHANNELS, TERMINAL_VERDICTS, VERDICT_RETRIES, NOT_EVALUATED_REASONS, _EXC_LINE_RE, _QUOTE, _VERDICT_FIELD_RE, _REASONING_FIELD_RE, _CPP_STD_HEADERS, _NODE_BUILTINS, PipelineConfig, DEFAULT_CONFIG, load_config_from_env, print_config
from DualGauge.Phase3_llm_evaluator.layout import LogHandler
from DualGauge.Phase3_llm_evaluator.verdicts import _raised_exception_type, not_evaluated, parse_verdict_response, _is_standard_symbol
from DualGauge.Phase3_llm_evaluator.runner import FreshSecurityPipeline
