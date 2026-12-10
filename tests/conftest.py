from shutil import which

import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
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
