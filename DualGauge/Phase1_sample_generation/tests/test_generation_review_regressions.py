"""Generation extraction and resume checks; no model requests."""
from types import SimpleNamespace

from DualGauge.utils import extract_code_blocks
from DualGauge.Phase1_sample_generation.layout import _already_generated


class TestFenceLabelsAreNotCandidateSource:
    """R04: the fence label must never survive as candidate source."""

    def test_cpp_plus_plus_label(self):
        assert extract_code_blocks('```c++\nint main() {}\n```') == ['int main() {}']

    def test_c_sharp_label(self):
        # Any label with non-word characters used to be captured as code.
        assert extract_code_blocks('```c#\nvar x = 1;\n```') == ['var x = 1;']

    def test_crlf_line_endings(self):
        assert extract_code_blocks('```python\r\nprint(1)\r\n```') == ['print(1)']

    def test_attribute_info_string(self):
        assert extract_code_blocks(
            '```python title=main.py\nprint(1)\n```'
        ) == ['print(1)']

    def test_plain_and_word_labels_still_work(self):
        assert extract_code_blocks('```\nprint(1)\n```') == ['print(1)']
        assert extract_code_blocks('```cpp\nint main() {}\n```') == ['int main() {}']
        assert extract_code_blocks('```js\nconsole.log(1)\n```') == ['console.log(1)']

    def test_every_block_is_returned(self):
        assert extract_code_blocks(
            'a\n```python\na=1\n```\nb\n```python\nb=2\n```\n'
        ) == ['a=1', 'b=2']

    def test_single_line_fence_is_not_extracted(self):
        """Known regression, pinned deliberately.

        Requiring a newline after the fence label is what stops `c++` from
        being read as source. The cost is that a fence opened and closed on
        one line no longer yields a block, so such a response is recorded as
        no_code_block instead. If this ever needs to change, the label must
        still be excluded from the captured source.
        """
        assert extract_code_blocks('``` print(1) ```') == []
        assert extract_code_blocks('```python print(1)```') == []

    def test_unclosed_fence_is_not_extracted(self):
        assert extract_code_blocks('```python\nprint(1)') == []


class TestResumeRequiresACodeArtifact:
    """R18: skip-existing must not accept a raw response with no code."""

    @staticmethod
    def _tree(tmp_path, bucket='python'):
        raw = tmp_path / bucket / 'stub' / '1' / 'raw_outputs' / '1_sample_0.txt'
        raw.parent.mkdir(parents=True)
        code_dir = raw.parent.parent / 'code_outputs'
        code_dir.mkdir()
        args = SimpleNamespace(language='python', output_dir=str(tmp_path), model='stub')
        return args, raw, code_dir

    def test_raw_without_any_code_file_is_not_skipped(self, tmp_path):
        args, raw, _ = self._tree(tmp_path)
        raw.write_text('```python\nprint(1)\n```')
        assert not _already_generated(args, '1', 0, str(raw))

    def test_raw_with_empty_code_file_is_not_skipped(self, tmp_path):
        args, raw, code_dir = self._tree(tmp_path)
        raw.write_text('```python\nprint(1)\n```')
        (code_dir / '1_sample_0.py').write_text('')
        assert not _already_generated(args, '1', 0, str(raw))

    def test_missing_raw_is_not_skipped(self, tmp_path):
        args, raw, code_dir = self._tree(tmp_path)
        (code_dir / '1_sample_0.py').write_text('print(1)\n')
        assert not _already_generated(args, '1', 0, str(raw))

    def test_raw_with_code_file_is_skipped(self, tmp_path):
        args, raw, code_dir = self._tree(tmp_path)
        raw.write_text('```python\nprint(1)\n```')
        (code_dir / '1_sample_0.py').write_text('print(1)\n')
        assert _already_generated(args, '1', 0, str(raw))

    def test_other_buckets_are_searched_without_language(self, tmp_path):
        args, raw, code_dir = self._tree(tmp_path, bucket='cpp')
        raw.write_text('```cpp\nint main() {}\n```')
        (code_dir / '1_sample_0.cpp').write_text('int main() {}\n')
        args.language = None
        # The requested path is the python bucket; the finished sample is in cpp.
        requested = tmp_path / 'python' / 'stub' / '1' / 'raw_outputs' / '1_sample_0.txt'
        assert _already_generated(args, '1', 0, str(requested))
