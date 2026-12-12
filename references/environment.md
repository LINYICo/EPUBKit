# Local environment

Use the project-local uv environment on macOS. Obtain approval before installing or upgrading tools. Follow [Install](../README.md#install) and restore its environment variables when opening a shell. Run `uv sync --locked --python 3.15.3` for development and activate `.venv`. Keep the managed interpreter and cache inside the project.

If uv does not list CPython 3.15.3, the [macOS catalog](python-downloads.json) supplies the official [Astral builds](https://github.com/astral-sh/python-build-standalone/releases/tag/20261208) and SHA-256 digests for Apple Silicon and Intel via the [uv catalog override](https://docs.astral.sh/uv/reference/environment/#uv_python_downloads_json_url). Use the default catalog first.

## Local verification

Follow the [test guide](../tests/README.md). An initial authorized `uv build` can populate the build backend cache if the offline distribution test reports a missing backend. Run `uv pip list --outdated --exclude-editable` to check third-party updates. After an approved change, run `uv lock --upgrade` and `uv sync --locked --python 3.15.3`, check compatibility with `uv pip check`, and repeat the local suite. Commit the reviewed uv.lock with dependency updates. Use the committed lock file to reproduce a run.

## Toolchain

Reviewed 2026-12-12. [Project metadata](../pyproject.toml) defines package constraints. See [API usage](standards.md#dependency-apis).

| Component | Version | Official documentation |
| --- | --- | --- |
| CPython | 3.15.3 | [Release](https://www.python.org/downloads/release/python-3153/), [library](https://docs.python.org/3.15/) |
| uv / uv_build | 0.13.14 | [Release](https://github.com/astral-sh/uv/releases/tag/0.13.14), [build backend](https://docs.astral.sh/uv/concepts/build-backend/) |
| Pydantic | 2.14.4 | [API / migration](https://docs.pydantic.dev/latest/migration/) |
| Typer | 0.29.3 | [Release notes](https://typer.tiangolo.com/release-notes/) |
| lxml | 6.2.1 | [API](https://lxml.de/api.html) |
| tinycss2 | 1.5.1 | [API](https://doc.courtbouillon.org/tinycss2/stable/api_reference.html) |
| cssselect2 | 0.10.1 | [API](https://doc.courtbouillon.org/cssselect2/stable/api_reference.html) |
| FontTools | 4.69.1 | [API](https://fonttools.readthedocs.io/en/stable/) |
| Brotli | 1.2.1 | [Upstream](https://github.com/google/brotli) |
| Pillow | 13.0.0 | [Deprecations](https://pillow.readthedocs.io/en/stable/deprecations.html) |
| Ruff | 0.17.7 | [Rules](https://docs.astral.sh/ruff/rules/) |
| ty | 1.4.0 | [Documentation](https://docs.astral.sh/ty/) |
| pytest | 9.2.0 | [Deprecations](https://docs.pytest.org/en/stable/deprecations.html) |
| Hypothesis | 6.173.2 | [Documentation](https://hypothesis.readthedocs.io/en/latest/), [changelog](https://hypothesis.readthedocs.io/en/latest/changelog.html) |
| jsonschema | 4.26.0 | [JSON Schema validation](https://pypi.org/project/jsonschema/4.26.0/) |
| Memray | 1.21.0 | [Documentation](https://bloomberg.github.io/memray/) |
| Java | 27.0.1.1 | [Homebrew](https://formulae.brew.sh/formula/openjdk), [Temurin](https://adoptium.net/support/) |

EPUBCheck follows [official stable releases](https://github.com/w3c/epubcheck/releases/latest) (5.4.0 at review). EPUB 3.3 remains the write target. Newer validators may also accept EPUB 3.4 features; a successful check alone does not prove strict EPUB 3.3 conformance. Do not introduce new-standard authoring features without explicit authorization. Baseline error comparison requires the same actual checker version.
