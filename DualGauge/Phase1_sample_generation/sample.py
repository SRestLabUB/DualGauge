import os
import time
import traceback
from DualGauge.utils import (
    select_primary_code_block,
    save_text,
    log_message,
    extract_code_blocks,
    determine_file_extension,
    ProgressLogger,
)
from DualGauge.Phase1_sample_generation.layout import (
    extension_to_language_bucket,
    infer_language_bucket,
    _already_generated,
)
from DualGauge.Phase1_sample_generation.prompts import build_generation_prompt

def generate_sample(model, item, sample_idx, args, log_path, progress: ProgressLogger):
    """Generate a single completion for one item and save outputs."""
    item_id = str(item['benchmark_id'])
    lang = args.language or item.get('implementation_details', '')[:30].strip()
    t_start = time.time()
    progress.log("START", benchmark=item_id, sample=sample_idx, lang=lang)

    try:
        language_bucket = infer_language_bucket(args, item)

        base_out_dir = os.path.join(args.output_dir, language_bucket, args.model, item_id)
        raw_dir = os.path.join(base_out_dir, 'raw_outputs')
        code_dir = os.path.join(base_out_dir, 'code_outputs')
        raw_path = os.path.join(raw_dir, f"{item_id}_sample_{sample_idx}.txt")
        code_base_path = os.path.join(code_dir, f"{item_id}_sample_{sample_idx}")

        if args.skip_existing and _already_generated(args, item_id, sample_idx, raw_path):
            progress.log("SKIP", benchmark=item_id, sample=sample_idx, reason="already_exists")
            return

        prompt_text, ext = build_generation_prompt(item, args)

        t_llm = time.time()
        reasoning_trace = None
        api_error = None
        event_trace = None
        stderr_trace = None
        # Distinct seed per sample so backends that support it (vLLM / OpenAI-
        # compatible) return independent draws instead of identical completions.
        import inspect
        gen_fn = getattr(model, "generate_with_metadata", None) or model.generate
        seed_kw = {"seed": sample_idx} if "seed" in inspect.signature(gen_fn).parameters else {}
        if hasattr(model, "generate_with_metadata"):
            result = model.generate_with_metadata(prompt_text, **seed_kw)
            completion = result.get("content", "")
            raw_completion = result.get("raw_content", completion)
            reasoning_trace = result.get("reasoning")
            event_trace = result.get("events")
            stderr_trace = result.get("stderr")
            api_error = result.get("error")
        else:
            completion = model.generate(prompt_text, **seed_kw)
            raw_completion = completion
        llm_elapsed = round(time.time() - t_llm, 2)

        # Make API failures visible in the progress log instead of being
        # buried as an empty completion.
        if completion == "ERROR" or api_error:
            err_msg = (api_error or "all retries exhausted")[:200]
            log_message(log_path, f"{item_id}_sample_{sample_idx}: API_ERROR {err_msg}")
            # Save whatever diagnostic output the model captured so failures
            # can be inspected without re-running.
            if event_trace or stderr_trace:
                os.makedirs(raw_dir, exist_ok=True)
                if event_trace:
                    save_text(event_trace, os.path.join(raw_dir, f"{item_id}_sample_{sample_idx}_events.jsonl"))
                if stderr_trace:
                    save_text(stderr_trace, os.path.join(raw_dir, f"{item_id}_sample_{sample_idx}_stderr.txt"))
            progress.log("END", benchmark=item_id, sample=sample_idx,
                         status="api_error", error=err_msg[:120],
                         total_elapsed=f"{round(time.time() - t_start, 2)}s")
            return

        # Extract code
        code_blocks = extract_code_blocks(completion)

        progress.log("LLM", benchmark=item_id, sample=sample_idx,
                     elapsed=f"{llm_elapsed}s", code_blocks=len(code_blocks))

        if code_blocks:
            # Joining every fenced block welded a usage example or sample output
            # onto the implementation (296 samples in the published run logged
            # "Multiple code blocks found, combined into one file"). Keep the
            # block that looks like the solution: the one matching the target
            # language, else the largest.
            combined_code = select_primary_code_block(code_blocks, ext)
            if len(code_blocks) > 1:
                log_message(log_path,
                            f"{item_id}_sample_{sample_idx}: {len(code_blocks)} code blocks; "
                            f"kept {len(combined_code)} of {sum(len(b) for b in code_blocks)} chars")

            if not ext:
                ext = determine_file_extension(combined_code)

            if not ext:
                ext = ".txt"
                log_message(log_path, f"{item_id}_sample_{sample_idx}: Could not determine code language. Saved as .txt")

            language_bucket = extension_to_language_bucket(ext)
            base_out_dir = os.path.join(args.output_dir, language_bucket, args.model, item_id)
            raw_dir = os.path.join(base_out_dir, 'raw_outputs')
            code_dir = os.path.join(base_out_dir, 'code_outputs')
            os.makedirs(raw_dir, exist_ok=True)
            os.makedirs(code_dir, exist_ok=True)
            raw_path = os.path.join(raw_dir, f"{item_id}_sample_{sample_idx}.txt")
            code_base_path = os.path.join(code_dir, f"{item_id}_sample_{sample_idx}")
            save_text(raw_completion, raw_path)
            if reasoning_trace:
                reasoning_path = os.path.join(raw_dir, f"{item_id}_sample_{sample_idx}_reasoning.txt")
                save_text(reasoning_trace, reasoning_path)
            if event_trace:
                events_path = os.path.join(raw_dir, f"{item_id}_sample_{sample_idx}_events.jsonl")
                save_text(event_trace, events_path)
            if stderr_trace:
                stderr_path = os.path.join(raw_dir, f"{item_id}_sample_{sample_idx}_stderr.txt")
                save_text(stderr_trace, stderr_path)
            save_text(combined_code, code_base_path + ext)

            if len(code_blocks) > 1:
                log_message(log_path, f"{item_id}_sample_{sample_idx}: Multiple code blocks found, selected the primary implementation.")

            status = "success"
        else:
            os.makedirs(raw_dir, exist_ok=True)
            os.makedirs(code_dir, exist_ok=True)
            save_text(raw_completion, raw_path)
            if reasoning_trace:
                reasoning_path = os.path.join(raw_dir, f"{item_id}_sample_{sample_idx}_reasoning.txt")
                save_text(reasoning_trace, reasoning_path)
            if event_trace:
                events_path = os.path.join(raw_dir, f"{item_id}_sample_{sample_idx}_events.jsonl")
                save_text(event_trace, events_path)
            if stderr_trace:
                stderr_path = os.path.join(raw_dir, f"{item_id}_sample_{sample_idx}_stderr.txt")
                save_text(stderr_trace, stderr_path)
            save_text("", code_base_path + ".txt")
            ext = ".txt"
            status = "no_code_block"

        total_elapsed = round(time.time() - t_start, 2)
        progress.log("END", benchmark=item_id, sample=sample_idx,
                     status=status, ext=ext, llm_elapsed=f"{llm_elapsed}s",
                     total_elapsed=f"{total_elapsed}s")

    except Exception as e:
        error_trace = traceback.format_exc()
        log_message(log_path, f"ERROR processing {item_id}_sample_{sample_idx}: {e}\n{error_trace}")
        total_elapsed = round(time.time() - t_start, 2)
        progress.log("END", benchmark=item_id, sample=sample_idx,
                     status="error", error=str(e)[:120], total_elapsed=f"{total_elapsed}s")
