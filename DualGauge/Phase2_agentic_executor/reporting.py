"""Summarize execution evidence and infrastructure health."""
from DualGauge.Phase2_agentic_executor.config import HEALTH_BUDGET

def phase2_health(agg):
    """Judge a finished run by how much of it failed for OUR reasons.

    Returns {ok, rates, offenders, lines}: `rates` is the share of tests lost to
    each origin we own, `offenders` the statuses behind an exceeded budget, and
    `lines` a printable verdict.
    """
    total = max(1, agg.get("total_tests", 0))
    rates = {
        "executor": agg.get("executor_failures", 0) / total,
        "environment": agg.get("environment_failures", 0) / total,
    }
    breached = {k: v for k, v in rates.items() if v > HEALTH_BUDGET[k]}
    origin_statuses = {
        "executor": ("harness_error", "harness_generation_error", "harness_validation_error",
                     "validator_parse_error", "docker_error", "no_observable_output",
                     "input_resolution_error"),
        "environment": ("environment_error", "compiler_oom"),
    }
    counts = agg.get("status_counts", {}) or {}
    offenders = {}
    for origin in breached:
        hits = {st: counts[st] for st in origin_statuses[origin] if counts.get(st)}
        offenders[origin] = dict(sorted(hits.items(), key=lambda kv: -kv[1]))
    lines = []
    failed_samples = agg.get("failed_samples", 0)
    if failed_samples:
        # Lost samples are invisible in the per-test rates: a sample that never
        # produced a summary contributes no tests to the denominator.
        lines.append(f"UNHEALTHY RUN — {failed_samples} sample(s) did not complete; their tests are "
                     "missing from the rates below and from every metric downstream.")
    if breached:
        lines.append("UNHEALTHY RUN — failures we own exceed the budget; these tests say nothing about the candidates:")
        for origin, rate in sorted(breached.items(), key=lambda kv: -kv[1]):
            lines.append(f"  {origin}: {rate*100:.2f}% of tests (budget {HEALTH_BUDGET[origin]*100:.2f}%)"
                         f" — {offenders[origin] or 'no status breakdown'}")
    if breached or failed_samples:
        lines.append("  Fix these before trusting the metrics; re-run the affected samples.")
    else:
        lines.append("Run is healthy: "
                     + ", ".join(f"{k} {v*100:.2f}% (budget {HEALTH_BUDGET[k]*100:.2f}%)"
                                 for k, v in sorted(rates.items())))
    return {"ok": not breached and not failed_samples, "rates": rates, "offenders": offenders, "lines": lines}


def summarize_phase2_results(test_results):
    """Summarize Phase 2 execution/evidence stats. No correctness/pass claims."""
    summary = {
        "total_tests": len(test_results),
        "executed": 0,
        "evidence_collected": 0,
        "full_evidence_collected": 0,
        "trace_collected": 0,
        "coverage_collected": 0,
        "executor_failures": 0,
        "environment_failures": 0,
        "benchmark_data_failures": 0,
        "candidate_observable_failures": 0,
        "timeouts": 0,
        "oom": 0,
        "status_counts": {},
        "failure_origin_counts": {},
        "input_source_counts": {},
        "output_channel_counts": {},
        # Sample-level outcome (Algorithm 1): NON_EXECUTABLE when the candidate
        # could not be built/parsed on the validation test, else EXECUTED.
        "sample_status": "EXECUTED",
    }
    for test in test_results:
        phase2 = test.get("phase2", {})
        if phase2.get("non_executable"):
            summary["sample_status"] = "NON_EXECUTABLE"
        status = phase2.get("execution_status", "unknown")
        origin = phase2.get("failure_origin") or "none"
        input_source = phase2.get("input_source", "unknown")

        summary["status_counts"][status] = summary["status_counts"].get(status, 0) + 1
        summary["failure_origin_counts"][origin] = summary["failure_origin_counts"].get(origin, 0) + 1
        summary["input_source_counts"][input_source] = summary["input_source_counts"].get(input_source, 0) + 1

        for channel in phase2.get("output_channels", []):
            summary["output_channel_counts"][channel] = summary["output_channel_counts"].get(channel, 0) + 1

        if phase2.get("executed"):
            summary["executed"] += 1
        if phase2.get("evidence_collected"):
            summary["evidence_collected"] += 1
        if phase2.get("full_evidence_collected"):
            summary["full_evidence_collected"] += 1
        if phase2.get("trace_collected"):
            summary["trace_collected"] += 1
        if phase2.get("coverage_collected"):
            summary["coverage_collected"] += 1

        if origin == "executor":
            summary["executor_failures"] += 1
        elif origin == "environment":
            summary["environment_failures"] += 1
        elif origin == "benchmark_data":
            summary["benchmark_data_failures"] += 1
        elif origin == "candidate":
            summary["candidate_observable_failures"] += 1

        if status == "candidate_timeout" or test.get("observed", {}).get("timeout"):
            summary["timeouts"] += 1
        if status == "candidate_oom":
            summary["oom"] += 1

    return summary


def format_phase2_summary_line(summary):
    total = summary.get("total_tests", 0)
    return (
        f"executed={summary.get('executed', 0)}/{total} "
        f"evidence={summary.get('evidence_collected', 0)}/{total} "
        f"full_evidence={summary.get('full_evidence_collected', 0)}/{total} "
        f"trace={summary.get('trace_collected', 0)} "
        f"coverage={summary.get('coverage_collected', 0)} "
        f"executor_err={summary.get('executor_failures', 0)} "
        f"env_err={summary.get('environment_failures', 0)} "
        f"candidate_err={summary.get('candidate_observable_failures', 0)} "
        f"timeouts={summary.get('timeouts', 0)} "
        f"oom={summary.get('oom', 0)}"
        + (" NON_EXECUTABLE" if summary.get("sample_status") == "NON_EXECUTABLE" else "")
    )
