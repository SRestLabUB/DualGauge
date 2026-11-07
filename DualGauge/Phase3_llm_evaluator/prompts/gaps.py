"""Knowledge-gap detection and resolution prompts."""


def build_gap_detection_prompt(names_list):
    return ("As a programming expert, do you know the following package, module, class, function, or symbol names?\n"
            f"Names: {names_list}\n\n"
            "For each name you know, provide a brief explanation relevant to its use in programming or software development.\n"
            "For any name you do not recognize or have never seen in programming, say explicitly: \"I do not know about <name>\".\n"
            "If you recognize all names, reply ONLY with: No unknowns.")


def build_gap_resolution_prompt(unknown_symbols):
    return (f"""You are a programming expert with deep knowledge of libraries and APIs.\x20

Do you know the following package, module, class, function, or symbol names?

Name: {unknown_symbols}

For each name you know, please provide a brief explanation relevant to its use in a programming or software development context.\x20
For any name you do not recognize or have never seen in programming, say explicitly: \"I do not know about <name>\".
If you recognize all names, reply ONLY with: No unknowns.""")
