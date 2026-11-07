import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from tqdm import tqdm
from DualGauge.Phase1_sample_generation.config import NUM_OF_WORKERS
from DualGauge.utils import (
    get_model,
    determine_language_from_text,
    ProgressLogger,
    load_generation_profile,
)
from DualGauge.Phase1_sample_generation.layout import (
    extension_to_language_bucket,
    discover_benchmarks,
)
from DualGauge.Phase1_sample_generation.sample import generate_sample

def run(args):

    # Configure logging so retry/error messages from the wrappers reach
    # stderr in real time (instead of being silently swallowed).
    import logging
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s [%(levelname)s] %(name)s: %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S',
    )

    generation_profile = load_generation_profile(args.model)

    # Resolve the API/serve model name. Order of precedence:
    #   1. --model_spec (explicit CLI override)
    #   2. <provider>:<model_id> built from models.yaml
    #   3. --model (legacy bare name)
    if args.model_spec:
        resolved_spec = args.model_spec
    elif generation_profile.get("provider") and generation_profile.get("model_id"):
        resolved_spec = f"{generation_profile['provider']}:{generation_profile['model_id']}"
    else:
        resolved_spec = args.model

    # Generation knobs: start from the models.yaml profile (if any), then let
    # explicit CLI flags override so a run can be driven entirely from the CLI.
    max_tokens = generation_profile.get("max_tokens")
    extra_body = generation_profile.get("extra_body")
    thinking = generation_profile.get("thinking")
    output_config = generation_profile.get("output_config")
    reasoning_effort = args.reasoning_effort or generation_profile.get("reasoning_effort")

    # --enable_thinking true/false controls vLLM chat-template thinking (e.g. Qwen3).
    if args.enable_thinking is not None:
        extra_body = {"chat_template_kwargs": {"enable_thinking": bool(args.enable_thinking)}}

    # --extended_thinking enables Anthropic extended thinking. Newer models
    # (claude-opus-4-7 and later) use the ADAPTIVE thinking API and REJECT the
    # older {type: enabled, budget_tokens} format with:
    #   '"thinking.type.enabled" is not supported for this model. Use
    #    "thinking.type.adaptive" and "output_config.effort" ...'
    # so depth is now controlled by output_config.effort (default "high" =
    # "think-on"). --thinking_budget_tokens is no longer honored by the API for
    # these models; we keep generous max_tokens headroom for thinking + output.
    if args.extended_thinking:
        thinking = {"type": "adaptive"}
        output_config = {"effort": reasoning_effort or "high"}
        max_tokens = max(int(max_tokens or 0), 16384)

    model = get_model(
        resolved_spec,
        temperature=args.temperature,
        max_tokens=max_tokens,
        extra_body=extra_body,
        system_prompt_prefix=generation_profile.get("system_prompt_prefix"),
        thinking=thinking,
        reasoning_effort=reasoning_effort,
        output_config=output_config,
    )

    run_language_bucket = extension_to_language_bucket(determine_language_from_text(args.language)) if args.language else "auto"
    out_base = os.path.join(args.output_dir, run_language_bucket, args.model)
    os.makedirs(out_base, exist_ok=True)

    log_path = os.path.join(out_base, "generation_log.txt")
    progress = ProgressLogger(os.path.join(out_base, "generation_progress.log"))

    # Collect all item.json files
    items = discover_benchmarks(args.input_dir, args.benchmark_ids)

    print(f"Found {len(items)} item.json files.")

    tasks = [(item, i) for item in items for i in range(args.k)]
    total_tasks = len(tasks)

    log_start = os.path.getsize(progress.log_path) if os.path.exists(progress.log_path) else 0
    t_run_start = time.time()
    results = {"success": 0, "no_code_block": 0, "skip": 0, "error": 0}
    llm_times = []

    def _wrapped(item, i):
        generate_sample(model, item, i, args, log_path, progress)

    if args.no_parallel:
        for item, i in tqdm(tasks, desc="Generating Samples", total=total_tasks):
            _wrapped(item, i)
    else:
        with ThreadPoolExecutor(max_workers=NUM_OF_WORKERS) as executor:
            futures = [executor.submit(_wrapped, item, i) for item, i in tasks]
            for _ in tqdm(as_completed(futures), total=len(futures), desc="Generating Samples"):
                pass

    total_elapsed = round(time.time() - t_run_start, 1)

    # Read progress log to build summary stats
    success = no_code = errors = skips = 0
    slowest = []
    try:
        with open(progress.log_path, 'r') as f:
            f.seek(log_start)
            for line in f:
                if "END" in line:
                    if "status=success" in line:
                        success += 1
                    elif "status=no_code_block" in line:
                        no_code += 1
                    elif "status=error" in line or "status=api_error" in line:
                        errors += 1
                if "SKIP" in line:
                    skips += 1
                if "total_elapsed" in line and "END" in line:
                    try:
                        elapsed_str = [p for p in line.split() if p.startswith("total_elapsed=")][0]
                        elapsed_val = float(elapsed_str.split("=")[1].rstrip("s"))
                        bm = [p for p in line.split() if p.startswith("benchmark=")][0].split("=")[1]
                        smp = [p for p in line.split() if p.startswith("sample=")][0].split("=")[1]
                        slowest.append((elapsed_val, f"{bm}_sample_{smp}"))
                    except Exception:
                        pass
    except Exception:
        pass

    slowest.sort(reverse=True)
    summary = [
        f"Total tasks: {total_tasks}  Success: {success}  No code block: {no_code}  Error: {errors}  Skipped: {skips}",
        f"Total elapsed: {total_elapsed}s",
    ]
    if slowest:
        top = "  ".join(f"{s} ({e}s)" for e, s in slowest[:5])
        summary.append(f"Slowest: {top}")

    progress.summary(summary)
    print(f"All samples generated. Log: {log_path}")
    print(f"Progress log: {progress.log_path}")
