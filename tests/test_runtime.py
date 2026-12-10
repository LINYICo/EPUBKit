import pytest

from epubkit.runtime import command_version, doctor


def test_missing_command() -> None:
    assert command_version(None, ["--version"]) == {"available": False, "version": None}


def test_doctor_reports_missing_dependency(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("epubkit.runtime.installed", lambda name: None)
    report = doctor()
    assert not report["ready"]
    assert report["smoke"] is None


def test_doctor_smoke_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("epubkit.runtime.installed", lambda name: "test")
    monkeypatch.setattr("epubkit.runtime.import_module", lambda name: object())
    monkeypatch.setattr(
        "epubkit.runtime.command_version",
        lambda path, args: {"available": True, "version": "EPUBCheck v5.4.0"},
    )
    monkeypatch.setattr("epubkit.runtime.sys.version_info", (3, 15, 3))
    monkeypatch.setattr("epubkit.runtime.sys.prefix", "/test/venv")
    monkeypatch.setattr("epubkit.runtime.sys.base_prefix", "/test/python")
    monkeypatch.setattr("epubkit.runtime.smoke_test", lambda: {"passed": False})
    report = doctor(smoke=True)
    assert not report["ready"]
    assert report["smoke"] == {"passed": False}
    assert report["epubcheck_required_version"] == "latest"
    assert report["epubcheck_min_version"] == "5.4.0"
