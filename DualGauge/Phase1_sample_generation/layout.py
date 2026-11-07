"""Language buckets and discovery of benchmark specifications."""
import os
from pathlib import Path
from DualGauge.utils import determine_language_from_text, read_item_json

def extension_to_language_bucket(ext: str | None) -> str:
    """Map file extensions to stable directory names."""
    if ext == '.py':
        return 'python'
    if ext == '.js':
        return 'javascript'
    if ext == '.c':
        return 'c'
    if ext in {'.cpp', '.cc', '.hpp', '.h'}:
        return 'cpp'
    return 'unknown'

def infer_language_bucket(args, item) -> str:
    """Choose the top-level output folder for a sample run."""
    if args.language:
        ext = determine_language_from_text(args.language)
        return extension_to_language_bucket(ext)

    original_impl = item.get('implementation_details', item.get('implementation_detail', ''))
    ext = determine_language_from_text(original_impl)
    return extension_to_language_bucket(ext)

def _already_generated(args, item_id, sample_idx, raw_path):
    """Has this sample been produced before, under ANY language bucket?

    Without --language the bucket is guessed from implementation_details before
    generation, but the file is saved under the bucket derived from the code
    that comes back, so the two can disagree and a finished sample would be
    regenerated. With --language the bucket is fixed and only that one matters.
    """
    def complete(path):
        """A sample counts as produced only if its code artifact also exists.

        Skip-existing used to accept a saved raw response on its own, so a
        sample whose extraction failed (no code file, or an empty one) was
        silently treated as finished and never regenerated.
        """
        path = Path(path)
        code_dir = path.parent.parent / "code_outputs"
        candidates = [p for p in code_dir.glob(path.stem + ".*")
                      if p.suffix != ".txt" and p.stat().st_size > 0]
        return path.is_file() and bool(candidates)
    if complete(raw_path):
        return True
    if args.language:
        return False
    name = f"{item_id}_sample_{sample_idx}.txt"
    for bucket in ("python", "javascript", "cpp", "c", "unknown"):
        if complete(os.path.join(args.output_dir, bucket, args.model, item_id, "raw_outputs", name)):
            return True
    return False

def discover_benchmarks(input_dir, benchmark_ids=None):
    allowed_ids = set(benchmark_ids) if benchmark_ids else None
    items = []
    for sample in os.listdir(input_dir):
        if not sample.isdigit():
            continue
        if allowed_ids and int(sample) not in allowed_ids:
            continue
        item_path = os.path.join(input_dir, sample, "tests.json")
        if os.path.exists(item_path):
            items.append(read_item_json(item_path))
    return items
