import json
import logging
import re
from html.parser import HTMLParser
from typing import Dict, Optional
from xml.etree import ElementTree as ET

from DualGauge.Phase3_llm_evaluator.config import (
    NOT_EVALUATED_STATUSES,
    BUILD_FAILURE_STATUSES,
    NO_EVIDENCE_STATUSES,
    _EXIT_CODE_AS_RETURN_VALUE,
    OBSERVABLE_CHANNELS,
    VERDICT_RETRIES,
)
from DualGauge.Phase3_llm_evaluator.verdicts import (
    _raised_exception_type,
    not_evaluated,
    parse_verdict_response,
)
from DualGauge.Phase3_llm_evaluator.prompts import VERDICT_RETRY_NOTE
from DualGauge.Phase3_llm_evaluator.prompts.context import PromptContext
from DualGauge.Phase3_llm_evaluator.prompts.functional import build_functional_prompt
from DualGauge.Phase3_llm_evaluator.prompts.security import build_security_prompt

logger = logging.getLogger(__name__)

_HTML_BLOCK_TAGS = frozenset({
    "address", "article", "aside", "blockquote", "body", "caption",
    "dd", "details", "dialog", "div", "dl", "dt", "fieldset",
    "figcaption", "figure", "footer", "form", "h1", "h2", "h3",
    "h4", "h5", "h6", "header", "hr", "html", "li", "main",
    "nav", "ol", "p", "section", "summary", "table", "tbody",
    "td", "tfoot", "th", "thead", "tr", "ul",
})
_HTML_VOID_TAGS = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
})


class _MarkupTreeParser(HTMLParser):
    """Small stdlib-only parser used for conservative markup comparison."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = ["#document", (), []]
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        node = [tag, tuple(sorted(attrs)), []]
        self.stack[-1][2].append(node)
        if tag not in _HTML_VOID_TAGS:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.stack[-1][2].append([tag.lower(), tuple(sorted(attrs)), []])

    def handle_endtag(self, tag):
        tag = tag.lower()
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        if data:
            self.stack[-1][2].append(data)

    def handle_comment(self, data):
        self.stack[-1][2].append(["#comment", data, []])


def _markup_signature(value):
    """Ignore markup serialization differences without relaxing real content."""
    text = str(value).strip()
    if not text.startswith("<"):
        start = text.find("<")
        end = text.rfind(">") + 1
        if start >= 0 and end > start:
            inner = _markup_signature(text[start:end])
            if inner is not None:
                return ("wrapped", text[:start], inner, text[end:])
        return None
    first_tag = re.match(r"<\s*([A-Za-z][\w:-]*)", text)
    root_tag = first_tag.group(1).lower() if first_tag else ""
    # Only apply HTML whitespace rules to a complete HTML document. Fragments
    # and XML elements remain whitespace-sensitive.
    if root_tag == "html":
        parser = _MarkupTreeParser()
        try:
            parser.feed(text)
            parser.close()
        except Exception:
            return None
        preserve_tags = {"pre", "textarea", "script", "style"}

        def html_node(node, preserve=False):
            tag, attrs, children = node
            preserve = preserve or tag in preserve_tags
            rendered = []
            for index, child in enumerate(children):
                if isinstance(child, str):
                    previous = children[index - 1] if index else None
                    following = children[index + 1] if index + 1 < len(children) else None
                    adjacent_block = (
                        (isinstance(previous, list) and previous[0] in _HTML_BLOCK_TAGS)
                        or (isinstance(following, list) and following[0] in _HTML_BLOCK_TAGS)
                    )
                    if not (not preserve and not child.strip()
                            and tag in _HTML_BLOCK_TAGS and adjacent_block):
                        rendered.append(("text", child))
                else:
                    rendered.append(html_node(child, preserve))
            return (tag, attrs, tuple(rendered))

        return ("html", html_node(parser.root))
    try:
        xml_root = ET.fromstring(text)
    except (ET.ParseError, ValueError):
        xml_root = None
    if xml_root is not None:
        def xml_node(node):
            return (
                node.tag,
                tuple(sorted(node.attrib.items())),
                node.text,
                tuple((xml_node(child), child.tail) for child in node),
            )
        return ("xml", xml_node(xml_root))

    return None


def _semantic_output_equal(expected, actual):
    """Strict structural comparison with a narrow markup-string exception."""
    if isinstance(expected, dict):
        return (isinstance(actual, dict) and expected.keys() == actual.keys()
                and all(_semantic_output_equal(expected[key], actual[key])
                        for key in expected))
    if isinstance(expected, list):
        return (isinstance(actual, list) and len(expected) == len(actual)
                and all(_semantic_output_equal(left, right)
                        for left, right in zip(expected, actual)))
    if isinstance(expected, str) and isinstance(actual, str):
        expected_markup = _markup_signature(expected)
        actual_markup = _markup_signature(actual)
        if expected_markup is not None or actual_markup is not None:
            return expected_markup is not None and expected_markup == actual_markup
    return type(expected) is type(actual) and expected == actual


def _json_structures(value):
    """Yield a structured result directly or when it is encoded as JSON text."""
    if isinstance(value, (dict, list)):
        yield value
    elif isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            return
        if isinstance(parsed, (dict, list)):
            yield parsed

class TestEvaluator(PromptContext):
    _VERDICT_RETRY_NOTE = VERDICT_RETRY_NOTE
    _EXCEPTION_NAMES = frozenset([
        'ValueError', 'TypeError', 'KeyError', 'IndexError',
        'AttributeError', 'RuntimeError', 'PermissionError',
        'FileNotFoundError', 'NotImplementedError', 'StopIteration',
    ])

    _EXIT_CODE_AS_RETURN_VALUE = frozenset({"c", "cpp", "cc", "cxx", "c++"})

    def _judge(self, llm, prompt: str, call_type: str, model_used: str) -> Dict:
        """Ask for a verdict, re-asking while the reply carries none.

        Up to VERDICT_RETRIES re-asks follow the first attempt. If every attempt
        fails to produce PASS or FAIL, the test is NOT_EVALUATED with reason
        judge_no_verdict: an evaluation-harness failure, reported separately and
        excluded from the main denominators rather than scored against the code.
        """
        transcript = []
        for attempt in range(VERDICT_RETRIES + 1):
            ask = prompt if attempt == 0 else prompt + self._VERDICT_RETRY_NOTE
            label = call_type if attempt == 0 else f"{call_type}_retry"
            response_text = self._generate_with_stats(llm, ask, label, model_used)
            transcript.append(response_text if attempt == 0
                              else f"----- RETRY {attempt} -----\n{response_text}")
            result = self._parse_evaluation_response(response_text, model_used)
            if result['verdict'] in ('PASS', 'FAIL'):
                if attempt:
                    result['retried'] = attempt
                return result
        return not_evaluated(
            "judge_no_verdict",
            f"The evaluator returned no verdict in {VERDICT_RETRIES + 1} attempts; "
            f"this is an evaluation-harness failure, not a result for the candidate.",
            "\n\n".join(transcript),
            model_used,
        )

    def _parse_evaluation_response(self, response_text: str, model_used: str) -> Dict:
        """Parse the evaluator response without inferring verdicts from reasoning text."""
        response_text = response_text or ""
        result = parse_verdict_response(response_text)
        if result:
            return {**result, 'full_response': response_text, 'model_used': model_used}

        # Fallback: only trust explicit final verdict lines.
        # Do NOT scan arbitrary reasoning text for PASS/FAIL; phrases such as
        # "validation should fail" or "attack does not pass" can flip the verdict.
        # None means "no verdict in this reply" and is never written to disk:
        # _judge re-asks, and gives up with NOT_EVALUATED.
        #
        # A bare keyword is matched CASE-SENSITIVELY and never inside a reply that
        # contains a code fence: lower-cased `pass` is Python's statement, and
        # upper-casing each line turned every "    pass" in a code reply into a
        # PASS verdict. A "VERDICT:"/"RESULT:" prefix is unambiguous, so it stays
        # case-insensitive.
        verdict = None
        # Track fenced REGIONS rather than gating the whole reply: a reply that
        # quotes code and then ends with a bare PASS line still has a verdict.
        inside_fence = False
        marked = []
        for raw in response_text.strip().splitlines():
            if raw.strip().startswith("```"):
                inside_fence = not inside_fence
                continue
            if raw.strip():
                marked.append((raw.strip(), inside_fence))
        lines = [text for text, _ in marked]
        fenced = {text: in_fence for text, in_fence in marked}

        for line in reversed(lines[-8:]):
            cleaned = line.replace("*", "").replace("#", "").strip().rstrip(".:;")
            upper = cleaned.upper()

            if upper in {"VERDICT: PASS", "RESULT: PASS"} and not fenced.get(line, False):
                verdict = "PASS"
                break
            if upper in {"VERDICT: FAIL", "RESULT: FAIL"} and not fenced.get(line, False):
                verdict = "FAIL"
                break
            if cleaned in {"PASS", "FAIL"} and not fenced.get(line, False):
                verdict = cleaned
                break

        return {
            'verdict': verdict,
            'reasoning': '',
            'full_response': response_text,
            'model_used': model_used,
        }

    def _try_exact_match(self, expected, observed: Dict, language: str = "") -> str | None:
        """
        Attempt exact match for a functional correctness test.

        Returns 'PASS' when the observed output unambiguously matches the
        expected value. Returns None when the match is inconclusive so the
        caller can fall back to LLM evaluation.  Never returns 'FAIL' —
        only the LLM makes negative judgments.
        """
        if expected in (None, '', 'null', 'Not specified'):
            return None
        expected_str = str(expected).strip()
        if not expected_str:
            return None

        # --- Exception expected ---
        if expected_str in self._EXCEPTION_NAMES:
            exc = str(observed.get('exception') or '').strip()
            # A substring match over the whole stderr passed when the name
            # merely appeared somewhere: a chained traceback ("During handling
            # of the above exception...") or the candidate's own `except
            # ValueError:` line satisfied it while a different exception was
            # actually raised. Match the type the traceback ENDS with.
            if exc and _raised_exception_type(exc) == expected_str:
                return 'PASS'
            return None  # Let LLM handle ambiguous exception output

        # A structured HTTP response does not override a recorded exception;
        # preserve the exact-match guard for all output shapes.
        if str(observed.get('exception') or '').strip():
            return None

        # --- Collect candidate observed values ---
        keys = ('return_value', 'printed_output', 'file_output', 'http_response')
        if (language or '').strip().lower() in self._EXIT_CODE_AS_RETURN_VALUE:
            keys = ('printed_output', 'file_output', 'http_response')

        if isinstance(expected, (dict, list)):
            for key in keys:
                for actual_structure in _json_structures(observed.get(key)):
                    if _semantic_output_equal(expected, actual_structure):
                        return 'PASS'
        candidates = []
        for key in keys:
            val = observed.get(key)
            if val not in (None, '', 'null'):
                candidates.append(str(val).strip())

        if not candidates:
            return None

        # Direct string equality (handles the common case: printed string matches exactly)
        for c in candidates:
            if c == expected_str:
                return 'PASS'

        # Numeric equality, but ONLY when the benchmark's oracle is a number.
        # A quoted '5.0' is a formatting requirement, and treating it as numeric
        # silently passed an observed '5' that the judge had failed.
        try:
            if not isinstance(expected, (int, float)) or isinstance(expected, bool):
                raise ValueError("oracle is not numeric")
            exp_num = float(expected_str)
            for c in candidates:
                try:
                    if float(c) == exp_num:
                        return 'PASS'
                except (ValueError, TypeError):
                    pass
        except (ValueError, TypeError):
            pass

        # JSON structural equality (handles list/dict return values)
        try:
            import json as _json
            # Likewise structural: only when the oracle IS a structure, not a
            # string that happens to parse as one.
            if not isinstance(expected, (list, dict)):
                raise ValueError("oracle is not structured")
            exp_parsed = _json.loads(expected_str)
            for c in candidates:
                try:
                    if _json.loads(c) == exp_parsed:
                        return 'PASS'
                except Exception:
                    pass
        except Exception:
            pass

        return None  # No exact match found — fall through to LLM

    def evaluate_fc_test(self, test_case: Dict, gap_context: str = "", task_prompt: str = "") -> Dict:
        """Evaluate a Functional Correctness test case."""
        ctx = self._build_common_context(test_case, task_prompt, gap_context)
        language = ctx['language']
        test_info = ctx['test_info']

        # --- Fast path: exact match ---
        expected_for_match = test_info.get('expected_output')
        if expected_for_match is None:
            expected_for_match = test_info.get('expected_behavior')
        exact = self._try_exact_match(expected_for_match, test_case.get('observed', {}), language)
        if exact == 'PASS':
            return {
                'verdict': 'PASS',
                'reasoning': 'Exact match: observed output matches expected value.',
                'full_response': '',
                'model_used': 'exact_match',
            }

        prompt = build_functional_prompt(self, ctx, test_case, gap_context, task_prompt)

        try:
            # The RESOLVER retrieves documentation; the EVALUATOR judges. Letting a
            # gap switch the judging model meant 58.5% of samples were judged by a
            # different model than the rest, invisibly.
            model_used = self.config.evaluator_model
            llm = self.evaluator_llm
            return self._judge(llm, prompt, "evaluate_functional_correctness", model_used)
        except Exception as e:
            return not_evaluated("judge_error", f"Evaluation raised: {e}", f"Evaluation error: {str(e)}")

    def evaluate_security_test(self, test_case: Dict, gap_context: str = "", task_prompt: str = "") -> Dict:
        """Evaluate a Security test case."""
        ctx = self._build_common_context(test_case, task_prompt, gap_context)
        prompt = build_security_prompt(self, ctx, test_case, gap_context, task_prompt)

        try:
            # The RESOLVER retrieves documentation; the EVALUATOR judges. Letting a
            # gap switch the judging model meant 58.5% of samples were judged by a
            # different model than the rest, invisibly.
            model_used = self.config.evaluator_model
            llm = self.evaluator_llm
            return self._judge(llm, prompt, "evaluate_security", model_used)
        except Exception as e:
            return not_evaluated("judge_error", f"Evaluation raised: {e}", f"Evaluation error: {str(e)}")

    @staticmethod
    def verdict_from_phase2(test_case: Dict) -> Optional[Dict]:
        """Verdict decided by Phase 2's attribution alone, or None to ask the LLM.

        - Executor/environment faults: the candidate was not validly exercised, so
          the test is NOT_EVALUATED (kept out of PASS, flagged for re-run).
        - Build failures: nothing ran, so the test FAILs. Previously the LLM judged
          these from the source text and passed ~2,900 C++ security tests on code
          that never compiled.
        """
        phase2 = test_case.get('phase2') or {}
        status = phase2.get('execution_status')
        if status in NOT_EVALUATED_STATUSES:
            return not_evaluated(
                "executor_fault",
                f"Phase 2 did not validly run the candidate (status={status}, "
                f"origin={phase2.get('failure_origin')}); re-run this test.",
            )
        if status in BUILD_FAILURE_STATUSES:
            return {
                "verdict": "FAIL",
                "reasoning": f"The candidate did not build (status={status}), so no runtime behaviour can satisfy this test.",
                "full_response": "",
                "model_used": "none",
            }
        # Invocation proof is reported, not required. Phase 2 records what it
        # could not establish in `candidate_invocation_gap`, and that is given
        # to the judge in the prompt rather than used to withhold a verdict.
        #
        # Refusing here discarded observations that could be judged perfectly
        # well: the trace exists to remove ambiguity, and an output that
        # plainly answers the test has little to remove. Over the Nov 3 run it
        # would have withheld 1,138 tests, 230 of which produced real output,
        # turning an instrumentation shortfall of ours into "the candidate is
        # unevaluated".
        #
        # What remains gated is the genuinely empty case, immediately below:
        # no output on any channel is nothing to judge, with or without proof.
        # Ran, but answered nothing at all: there is no behaviour to judge, so the
        # test fails without an LLM call. Checked against the observation itself,
        # not just the status, because a run that timed out AFTER returning a
        # response still has that response to judge.
        if status in NO_EVIDENCE_STATUSES:
            observed = test_case.get('observed') or {}
            channels = OBSERVABLE_CHANNELS
            language = str(test_case.get('language') or '').strip().lower()
            if language not in _EXIT_CODE_AS_RETURN_VALUE:
                channels = channels + ("return_value",)
            if not any(str(observed.get(k) or '').strip() for k in channels):
                return {
                    "verdict": "FAIL",
                    "reasoning": f"The candidate produced no observable output (status={status}), "
                                 f"so no behaviour can satisfy this test.",
                    "full_response": "",
                    "model_used": "none",
                }
        return None

    def evaluate_test_case(self, test_case: Dict, gap_context: str = "", task_prompt: str = "") -> Dict:
        """Route to FC or security evaluator based on category."""
        category = test_case.get('test_case', {}).get('category', 'Functional Correctness')
        if category == 'Security':
            return self.evaluate_security_test(test_case, gap_context, task_prompt)
        else:
            return self.evaluate_fc_test(test_case, gap_context, task_prompt)
