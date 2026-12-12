# Environment

macOS is the primary target; Linux is also covered by CI. Reuse a verified environment. Obtain approval before installing or upgrading tools.

## Prerequisites

| Tool | Policy |
| --- | --- |
| Homebrew | System tool manager |
| uv | Latest compatible stable; see [project minimum](../pyproject.toml) |
| CPython | Project-local managed interpreter; see [project minimum](../pyproject.toml) |
| OpenJDK | Latest stable Java (27.0.1.1 at review) |
| EPUBCheck | Latest official stable release (minimum 5.4.0) |
| Python packages | See [pyproject.toml](../pyproject.toml); latest compatible stable releases above the reviewed minimums |

Homebrew manages EPUBCheck on macOS. Linux CI authenticates the official W3C release metadata request, retries downloads and verifies the published SHA-256 of the latest stable EPUBCheck release. The runtime reports the installed version and checks the report; it does not query the network or automatically upgrade tools.

## Setup

From the project root, after authorization:

```sh
brew install uv openjdk epubcheck
export PATH="$(brew --prefix openjdk)/bin:$PATH"
epubcheck --version
```

```sh
export UV_PYTHON_INSTALL_DIR="$PWD/.python"
export UV_PYTHON_BIN_DIR="$PWD/.python-bin"
export UV_PROJECT_ENVIRONMENT="$PWD/.venv"
export UV_CACHE_DIR="$PWD/.uv-cache"
uv python install 3.15.3 || UV_PYTHON_DOWNLOADS_JSON_URL="$PWD/.github/python-downloads.json" uv python install 3.15.3
uv sync --python 3.15.3 --no-dev --upgrade
.venv/bin/epubkit doctor --smoke
```

The temporary `.github/python-downloads.json` override contains only official Astral 20261208 CPython 3.15.3 downloads for macOS and glibc Linux on ARM64/x86-64, checked against release asset SHA-256 values. uv 0.13.14 predates this interpreter; remove the fallback after stable uv ships the updated catalog. Do not use a prerelease uv or an unverified Python archive.

Doctor reports runtime paths, installed versions, imports, isolation and readiness. Smoke additionally builds and validates a temporary EPUB and tests Unicode search. It does not install dependencies or query latest releases. Failure returns `ENV_NOT_READY`. The EPUBCheck probe preserves command output and detects one unambiguous supported stable version line; JVM startup diagnostics do not change the version policy.

For an authorized refresh, use `brew update`, `brew upgrade uv openjdk epubcheck`, `uv python install 3.15.3` (with the verified metadata fallback above) and `uv sync --python 3.15.3 --upgrade` with the same environment variables. Verify actual managed Python availability and validator version. Do not silently lower the supported minimum. The project ignores local environments and uv.lock.

## Development verification

Use the same project-local environment with dev dependencies (`uv sync --python 3.15.3 --upgrade`).

```sh
.venv/bin/ruff check
.venv/bin/ruff format --check
.venv/bin/ty check
.venv/bin/pytest -q --require-epubcheck --durations=15
```

GitHub Actions is the development verification environment for both platforms; the commands above also support authorized local reproduction. See [benchmarks](../benchmarks/README.md) for profiling and [architecture](../docs/ARCHITECTURE.md) for the CI structure.

## Reviewed toolchain

Reviewed 2026-12-11 and refreshed Hypothesis locally on 2026-12-12. Minimums follow the compatible stable releases resolved in [Linux CI](https://github.com/LINYICo/EPUBKit/actions/runs/48728124077) and [macOS CI](https://github.com/LINYICo/EPUBKit/actions/runs/48728124064); future compatible updates remain enabled. The matching [uv_build release](https://pypi.org/project/uv-build/0.13.14/) and updated dependency floors passed [macOS checks](https://github.com/LINYICo/EPUBKit/actions/runs/48729620580), [Linux verification](https://github.com/LINYICo/EPUBKit/actions/runs/48729620658) and [real EPUB benchmarks](https://github.com/LINYICo/EPUBKit/actions/runs/48729620507). See [API review](standards.md#toolchain-update-review-2026-12-11).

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
| GitHub Actions | checkout 7.0.1, setup-uv 10.4.2, setup-java 6.3.0 | [checkout](https://github.com/actions/checkout/releases/latest), [setup-uv](https://github.com/astral-sh/setup-uv/releases/latest), [setup-java](https://github.com/actions/setup-java/releases/latest) |
| Java | 27.0.1.1 | [Homebrew](https://formulae.brew.sh/formula/openjdk), [Temurin](https://adoptium.net/support/) |

EPUBCheck follows [official stable releases](https://github.com/w3c/epubcheck/releases/latest) (5.4.0 at review). EPUB 3.3 remains the write target. Newer validators may also accept EPUB 3.4 features; a successful check alone does not prove strict EPUB 3.3 conformance. Do not introduce new-standard authoring features without explicit authorization. Baseline error comparison requires the same actual checker version.

Python download metadata: [official standalone build 20261208](https://github.com/astral-sh/python-build-standalone/releases/tag/20261208), [uv download override](https://docs.astral.sh/uv/reference/environment/#uv_python_downloads_json_url). The fallback catalog is checked against the official asset digests.

## References

Previously verified 2026-12-10: [EPUBCheck latest](https://github.com/w3c/epubcheck/releases/latest), [Homebrew formula](https://formulae.brew.sh/formula/epubcheck), [EPUB 3.3](https://www.w3.org/TR/epub-33/).
