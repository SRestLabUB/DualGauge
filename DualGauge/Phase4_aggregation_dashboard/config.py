"""Settings for Phase 4.

Constants only. Anything that accumulates while a run proceeds lives with the
code that accumulates it.
"""

# Which component a not_evaluated_reason blames.
FAULT_BUCKETS = {"executor_fault": "executor", "judge_no_verdict": "evaluator",
                 "judge_error": "evaluator", "unspecified": "unknown"}


# Default number of samples per problem to compute @k over.
DEFAULT_K = 1
