"""Each unavailable optional npm module must fail independently."""

from types import SimpleNamespace

from DualGauge.Phase2_agentic_executor import sample


def test_missing_node_packages_install_one_at_a_time(monkeypatch, tmp_path):
    calls = []

    def fake_run(args, **kwargs):
        calls.append(args)
        if args[:2] == ["node", "-e"]:
            return SimpleNamespace(returncode=0, stdout='["native-bad", "pure-good"]', stderr="")
        if args[-1] == "native-bad":
            return SimpleNamespace(returncode=1, stdout="", stderr="native build failed")
        return SimpleNamespace(returncode=0, stdout="installed", stderr="")

    monkeypatch.setattr(sample.subprocess, "run", fake_run)
    sample._install_missing_js_packages(
        ["native-bad", "pure-good"], False, None, None,
        str(tmp_path), str(tmp_path / "execution.log"))

    installs = [call for call in calls if call[0] == "npm"]
    assert installs == [
        ["npm", "install", "--no-save", "--prefer-offline", "--", "native-bad"],
        ["npm", "install", "--no-save", "--prefer-offline", "--", "pure-good"],
    ]


def test_globally_available_packages_are_not_reinstalled(monkeypatch, tmp_path):
    calls = []

    def fake_run(args, **kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=0, stdout="[]", stderr="")

    monkeypatch.setattr(sample.subprocess, "run", fake_run)
    sample._install_missing_js_packages(
        ["acorn"], False, None, None, str(tmp_path), str(tmp_path / "execution.log"))

    assert len(calls) == 1
    assert calls[0][:2] == ["node", "-e"]
