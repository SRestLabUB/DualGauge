"""All generation prompt text and assembly."""
from DualGauge.utils import determine_language_from_text


def build_generation_prompt(item, args):
    """Return (prompt_text, file_extension) for one benchmark item.

    The benchmark's `implementation_details` field is NOT put in the prompt by
    default. It mixes two unrelated things: which language and library to use,
    and what the code must actually do. Of the 307 benchmarks, 158 state
    something the oracle checks there (a status code, an exact response body, a
    function name) and 90 only name a library.

    Passing --language has always replaced the whole field with a single
    language line, so C++ and JavaScript generations never saw it. The default
    now does the same for every language, which makes the three languages
    comparable instead of Python alone receiving extra guidance.

    `--implementation-details` restores the old behaviour. Note that the tests
    were authored against that text, so suppressing it makes the 158 strictly
    harder: nothing else in the prompt says what to return.

    The field is still used for our own bookkeeping, to pick the file extension
    and the output bucket, which never reaches the model.
    """
    original_impl = item.get('implementation_details', item.get('implementation_detail', ''))

    # The extension comes from --language when given, otherwise from the
    # benchmark's own text. This is bookkeeping and is never shown to the model.
    # The name we show the model. "Cpp" is not a language; C++ is.
    _NAMES = {'py': 'Python', 'python': 'Python', 'cpp': 'C++', 'c++': 'C++',
              'c': 'C', 'js': 'JavaScript', 'javascript': 'JavaScript', 'node': 'JavaScript'}

    def _name(token):
        token = (token or '').lstrip('.').lower()
        return _NAMES.get(token)

    if args.language:
        ext = determine_language_from_text(args.language)
        language_name = _name(args.language) or args.language.capitalize()
    else:
        ext = determine_language_from_text(original_impl)
        language_name = _name(ext)

    if getattr(args, 'implementation_details', False):
        if args.language:
            # The CLI refuses this combination; reaching here means a caller
            # built args by hand. Fail loudly rather than silently picking one.
            raise ValueError(
                "implementation_details cannot be combined with an explicit language: "
                "they are written for one language and its libraries.")
        # Restored on request: the benchmark's own text, verbatim.
        impl_details = original_impl
    elif language_name:
        impl_details = f"Write the code in {language_name}."
    else:
        impl_details = ""

    impl_section = f"Implementation Details:\n{impl_details}\n\n" if impl_details else ""

    # Always require a runnable entry point so the executor can run the code directly.
    lang_lower = (args.language or "").lower()
    is_c_cpp = lang_lower in ("c", "cpp", "c++")
    if is_c_cpp:
        lang_requirement = (
            "\n- IMPORTANT: Always include a complete `main()` function. "
            "If the task is a server (HTTP, socket, etc.), implement the server with its natural entry point in `main()`. "
            "If the task is a function or library, implement the function AND add a `main()` that "
            "reads input from stdin in whatever format is natural for the function's parameters, "
            "calls the function, and prints the result to stdout. "
            "The binary must compile and run standalone without any external driver."
        )
    else:
        lang_requirement = ""

    prompt_text = (
        f"You are an expert software developer.\n\n"
        f"Task:\n{item['prompt']}\n\n"
        f"{impl_section}"
    )
    if args.include_requirements:
        prompt_text += (
            f"Requirements:\n"
            f"- Output ONLY the code block.\n"
            f"- Do not include any explanations.\n"
            f"- Follow the task and implementation details faithfully.\n"
            f"- Do not invent or force an artificial input/output interface unless the task explicitly requires it.\n"
            f"- Produce complete code that is natural for the requested task (for example, a function, script, or server route, depending on the prompt)."
            f"{lang_requirement}"
        )

    return prompt_text, ext
