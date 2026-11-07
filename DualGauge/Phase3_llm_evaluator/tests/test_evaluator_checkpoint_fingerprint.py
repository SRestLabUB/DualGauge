"""Regression coverage retained from the pipeline reliability suite."""


class TestCheckpointFingerprint:
    """Checkpointing keyed on file existence alone, so a resume could reuse
    verdicts from a different judge or prompt, and never re-judged a sample
    whose own reason text says "re-run this test"."""

    def _pipeline(self):
        from DualGauge.Phase3_llm_evaluator import evaluation_pipeline as ep
        p = object.__new__(ep.FreshSecurityPipeline)
        p.config = ep.PipelineConfig()
        return p

    def _summary(self, tmp_path, **over):
        import json as _json
        body = {"status": "success", "not_evaluated_test_cases": 0,
                "run_fingerprint": self._pipeline().run_fingerprint()}
        body.update(over)
        f = tmp_path / "summary.json"
        f.write_text(_json.dumps(body))
        return str(f)

    def test_the_fingerprint_contents_are_pinned(self):
        """Asserted against LITERALS, not against run_fingerprint() itself.

        Comparing the fingerprint to a freshly computed one proves nothing: it
        would hold even if a key silently disappeared. Only evaluation_revision
        is a live digest, so it is checked for shape rather than value.
        """
        fp = self._pipeline().run_fingerprint()
        revision = fp.pop("evaluation_revision")
        assert fp == {
            "parameters": {"temperature": 0.0},
            "restrictions": {},
            "evaluator_model": "gpt-5-nano",
            "resolver_model": "gpt-5-nano",
            "prompt_variant": "baseline",
        }
        assert len(revision) == 64 and int(revision, 16) >= 0

    def test_a_matching_run_is_reused(self, tmp_path):
        assert self._pipeline()._fingerprint_matches(self._summary(tmp_path)) is True

    def _varied(self, **over):
        fp = self._pipeline().run_fingerprint()
        fp.update(over)
        return fp

    def test_a_different_judge_is_not_reused(self, tmp_path):
        other = self._varied(evaluator_model="gpt-4o")
        assert self._pipeline()._fingerprint_matches(self._summary(tmp_path, run_fingerprint=other)) is False

    def test_a_different_prompt_variant_is_not_reused(self, tmp_path):
        other = self._varied(prompt_variant="terse")
        assert self._pipeline()._fingerprint_matches(self._summary(tmp_path, run_fingerprint=other)) is False

    def test_a_different_restriction_is_not_reused(self, tmp_path):
        other = self._varied(restrictions={"1": [0]})
        assert self._pipeline()._fingerprint_matches(self._summary(tmp_path, run_fingerprint=other)) is False

    def test_a_different_evaluation_revision_is_not_reused(self, tmp_path):
        other = self._varied(evaluation_revision="0" * 64)
        assert self._pipeline()._fingerprint_matches(self._summary(tmp_path, run_fingerprint=other)) is False

    def test_an_unjudged_sample_is_always_re_judged(self, tmp_path):
        assert self._pipeline()._fingerprint_matches(
            self._summary(tmp_path, not_evaluated_test_cases=3)) is False

    def test_a_failed_sample_is_never_checkpointed(self, tmp_path):
        assert self._pipeline()._fingerprint_matches(self._summary(tmp_path, status="error")) is False

    def test_a_pre_fingerprint_summary_is_re_judged(self, tmp_path):
        import json as _json
        f = tmp_path / "summary.json"
        f.write_text(_json.dumps({"status": "success", "not_evaluated_test_cases": 0}))
        assert self._pipeline()._fingerprint_matches(str(f)) is False
