import shutil
import subprocess
import sys

import pytest

from epubkit.runtime import command_version, doctor
from epubkit.validation import detected_epubcheck_version, supported_epubcheck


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


@pytest.mark.parametrize(
    ("output", "accepted"),
    [
        ("EPUBCheck v5.4.0", True),
        ("Picked up JAVA_TOOL_OPTIONS: -XX:ActiveProcessorCount=2\nEPUBCheck v5.4.0", True),
        ("EPUBCheck v5.4.0\nPicked up JAVA_TOOL_OPTIONS: -Xmx1g", True),
        ("EPUBCheck v5.3.0", False),
        ("EPUBCheck v5.4.0-beta", False),
        ("EPUBCheck v5.4.0\nEPUBCheck v5.5.0", False),
        ("EPUBCheck v5.4.0\nEPUBCheck v5.5.0-beta", False),
        ("Picked up JAVA_TOOL_OPTIONS: -Xmx1g", False),
    ],
)
def test_epubcheck_probe_versions(output: str, accepted: bool) -> None:
    assert (detected_epubcheck_version(output) is not None) == accepted
    if "\n" in output:
        assert not supported_epubcheck(output)


@pytest.mark.epubcheck
def test_epubcheck_probe_with_jvm_options(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JAVA_TOOL_OPTIONS", "-XX:ActiveProcessorCount=2")
    command = shutil.which("epubcheck")
    probe = command_version(command, ["--version"])
    assert probe["available"]
    assert detected_epubcheck_version(str(probe["version"])) is not None
    report = doctor()
    assert report["epubcheck_supported"]


def test_exact_schema_does_not_load_editors_or_drafts() -> None:
    probe = """
import sys
from epubkit.engine import tool_specs

assert tool_specs(True, operation="style.declaration_replace")["operation_schemas"]
assert "epubkit.draft" not in sys.modules
assert "epubkit.tools.css.styles" not in sys.modules
"""
    subprocess.run([sys.executable, "-c", probe], check=True)


def test_publication_dispatch_does_not_load_drafts() -> None:
    probe = """
import sys
from unittest.mock import patch
from epubkit import cli
from typer.testing import CliRunner

with patch.object(cli, "request_object", return_value={"operation": "publication.create"}):
    result = CliRunner().invoke(cli.app, ["execute", "plan.json"])
    assert result.exit_code == 1 and "INVALID_INPUT" in result.stdout
assert "epubkit.draft" not in sys.modules
"""
    subprocess.run([sys.executable, "-c", probe], check=True)
