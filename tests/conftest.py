from pathlib import Path
from shutil import which

import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--sample-dir", type=Path, help="Local directory of registered external EPUBs"
    )
    parser.addoption("--require-epubcheck", action="store_true", default=False)


def pytest_collection_modifyitems(
    config: pytest.Config, items: list[pytest.Item]
) -> None:
    if which("epubcheck") is not None:
        return
    if config.getoption("--require-epubcheck"):
        raise pytest.UsageError("EPUBCheck is required for this test run")
    for item in items:
        if item.get_closest_marker("epubcheck") is not None:
            item.add_marker(pytest.mark.skip(reason="EPUBCheck unavailable"))


@pytest.fixture
def accept_candidate(
    monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> None:
    if request.node.get_closest_marker("epubcheck"):
        pytest.fail("Publication integration must use the real validator")
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
