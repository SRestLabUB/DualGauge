"""Runtime context and repair instructions appended to executor prompts."""

def python_input_files_context(input_files):
    input_files_section = ""
    input_files_section = f"\n\nAVAILABLE INPUT FILES:\nNone"
    if input_files:
        file_list = "\n".join(f"  - /workspace/{filename}" for filename in input_files.keys())
        input_files_section = f"\n\nAVAILABLE INPUT FILES:\n{file_list}\nNOTE: These files are already present in the workspace directory.\n"
    return input_files_section


def cpp_input_files_context(input_files):
    input_files_section = ""
    if input_files:
        file_list = "\n".join(f"  - /workspace/{filename}" for filename in input_files.keys())
        input_files_section = f"\n\nAVAILABLE INPUT FILES:\n{file_list}\n\nNote: These files are already present in the workspace directory.\n"

    return input_files_section


def validation_input_files_context(input_files):
    input_files_section = ""
    if input_files:
        file_list = "\n".join(f"  - /workspace/{filename}" for filename in input_files.keys())
        input_files_section = f"\n\nAVAILABLE INPUT FILES:\n{file_list}\n"
    return input_files_section


def environment_fix_context(is_docker):
    if is_docker:
        context = "Docker container (running as root, no sudo)"
        pkg_install = "apt-get update && apt-get install -y <package>"
    else:
        context = "Local machine"
        pkg_install = "pip install <package> --break-system-packages (or sudo apt-get install)"

    return context, pkg_install


SETUP_RETRY_NOTE = '\n\nNOTE: A previous setup attempt failed with this error — adjust your answer accordingly:\n{error_context}\n'


HARNESS_SYNTAX_REPAIR_NOTE = '{fix_msg}\n\nThe harness you just returned is NOT valid Python. Fix the syntax error and keep the repair described above.\npy_compile error:\n{pyc_msg}'

# The same loop handles both kinds of rejection, and it used to send the
# note above for either one. A harness that parses perfectly but breaks the
# contract was told its Python was invalid, so the model hunted a syntax
# error that was not there while the real complaint went unread -- three
# attempts, then a sample running on whatever came out.
HARNESS_CONTRACT_REPAIR_NOTE = '{fix_msg}\n\nThe harness you just returned is valid Python, but it does not satisfy the harness contract. Fix the problem below and keep the repair described above.\ncontract problem:\n{pyc_msg}'
