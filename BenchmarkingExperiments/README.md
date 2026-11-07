# BenchmarkingExperiments

Every experimental output of the DualGauge study: the generated code samples,
the agentic executor's logs and traces, the LLM evaluator's verdicts, and the
aggregated metrics. The directory is excluded from version control because of
its size; only this file is tracked.

## Data access

The complete records are archived on Zenodo:
<https://doi.org/10.5281/zenodo.20480617>

## Layout

Each top-level directory is one experiment, and inside it the three phases keep
the same shape, so a sample can be followed from its prompt to its verdict by
holding `<language>/<model>/<benchmark_id>/sample_<n>` constant.

```
BenchmarkingExperiments/
├── securepass_k1_temp_0/        # the headline run: k=1, temperature 0
│   ├── generated_samples/       #   Phase 1 — raw model output and extracted code
│   ├── execution_results/       #   Phase 2 — result.json (evidence) + execution.log
│   └── evaluation_results/      #   Phase 3 — debug.json (per-test verdicts) + summary.json
├── securepass_k5_temp_0.8/      # the sampling run: k=5, temperature 0.8
├── evaluator_ablation/          # alternate judges and prompt variants (Phase 5)
├── external_benchmarks/         # BaxBench and CWEval comparison runs
└── human_labels/                # the validation set and its labelling protocol
```

Scale of the headline run: 21,910 samples and 269,979 per-test verdicts, across
45 Python, 14 C++ and 14 JavaScript model configurations.

## Reading a result

- `execution_results/.../result.json` — per test, the `test_case`, what was
  `observed` (printed output, exception, trace, HTTP response, exit code) and a
  `phase2` block giving `execution_status` and `failure_origin`. Phase 2 records
  evidence; it does not decide correctness.
- `evaluation_results/.../debug.json` — per test, the `evaluation` with its
  verdict (`PASS`, `FAIL` or `NOT_EVALUATED`), the reasoning, and which model
  produced it.
- `evaluation_results/.../summary.json` — per category counts, including
  `not_evaluated_test_cases` and `not_evaluated_by_reason`. A summary without a
  `schema_version` predates that contract, and Phase 4 will say so.

## Reproducing

Follow the Quick Start in the [root README](../README.md). Reproducing the
reported tables from the released records needs only the Phase 4 aggregation
step and no model API access; regenerating samples needs credentials for the
corresponding providers. Per-task execution logs are included so replication
cost can be estimated before committing to a full run.
