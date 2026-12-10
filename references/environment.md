# Environment

macOS is the primary target; Linux is also covered by CI. Reuse a verified environment. Obtain approval before installing or upgrading tools.

## Prerequisites

| Tool | Policy |
| --- | --- |
| Homebrew | System tool manager |
| uv | >= 0.13.13; latest compatible stable release |
| CPython | >= 3.15.3; project-local managed interpreter |
| OpenJDK | Latest stable Java (27.0.1.1 at review) |
| EPUBCheck | Official 5.3.0 release, pinned to EPUB 3.3 |
| Python packages | See [pyproject.toml](../pyproject.toml); latest compatible stable releases above the reviewed minimums |

Do not use the Homebrew EPUBCheck formula or substitute a different validator. The CLI rejects incompatible validator versions.

## Setup

From the project root, after authorization:

```sh
brew install uv openjdk
export PATH="$(brew --prefix openjdk)/bin:$PATH"
mkdir -p "$PWD/.epubcheck/bin"
curl --fail --location --silent --show-error https://github.com/w3c/epubcheck/releases/download/v5.3.0/epubcheck-5.3.0.zip -o "$PWD/.epubcheck/epubcheck.zip"
echo "6c07e68584b2e2ce2f89fe06e1246dfead3eb36b46b340e7d93524f29dcff6c5  $PWD/.epubcheck/epubcheck.zip" | shasum -a 256 -c
unzip -q "$PWD/.epubcheck/epubcheck.zip" -d "$PWD/.epubcheck"
printf '#!/bin/sh\nexec java -jar "%s" "$@"\n' "$PWD/.epubcheck/epubcheck-5.3.0/epubcheck.jar" > "$PWD/.epubcheck/bin/epubcheck"
chmod +x "$PWD/.epubcheck/bin/epubcheck"
export PATH="$PWD/.epubcheck/bin:$PATH"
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

The temporary `.github/python-downloads.json` override contains only official Astral 20261208 CPython 3.15.3 downloads for macOS and glibc Linux on ARM64/x86-64, checked against release asset SHA-256 values. uv 0.13.13 predates this interpreter; remove the fallback after stable uv ships the updated catalog. Do not use a prerelease uv or an unverified Python archive.

Doctor reports runtime paths, installed versions, imports, isolation and readiness. Smoke additionally builds and validates a temporary EPUB and tests Unicode search. It does not install dependencies or query latest releases. Failure returns `ENV_NOT_READY`.

For an authorized refresh, use `brew update`, `brew upgrade uv openjdk`, `uv python install 3.15.3` (with the verified metadata fallback above) and `uv sync --python 3.15 --upgrade` with the same environment variables. Verify actual managed Python availability and validator version. Do not silently lower the supported minimum. The project ignores local environments and uv.lock.

## Development verification

Use the same environment with dev dependencies (`uv sync --python 3.15 --upgrade`).

```sh
.venv/bin/ruff check
.venv/bin/ruff format --check
.venv/bin/ty check
.venv/bin/pytest -q --require-epubcheck --durations=15
```

Local development tests are currently deferred; GitHub CI runs the verification suite. See [benchmarks](../benchmarks/README.md) for profiling and [architecture](../docs/ARCHITECTURE.md) for CI structure.

## Reviewed toolchain

Verified 2026-12-10. Minimums follow the current stable releases resolved in [Linux CI](https://github.com/LINYICo/EPUBKit/actions/runs/48468708519); future compatible updates remain enabled.

| Component | Version | Official documentation |
| --- | --- | --- |
| CPython | 3.15.3 | [Release](https://www.python.org/downloads/release/python-3153/), [library](https://docs.python.org/3.15/) |
| uv / uv_build | 0.13.13 | [Release](https://github.com/astral-sh/uv/releases/tag/0.13.13), [build backend](https://docs.astral.sh/uv/concepts/build-backend/) |
| Pydantic | 2.14.4 | [API / migration](https://docs.pydantic.dev/latest/migration/) |
| Typer | 0.29.3 | [Release notes](https://typer.tiangolo.com/release-notes/) |
| lxml | 6.2.1 | [API](https://lxml.de/api.html) |
| tinycss2 | 1.5.1 | [API](https://doc.courtbouillon.org/tinycss2/stable/api_reference.html) |
| cssselect2 | 0.10.1 | [API](https://doc.courtbouillon.org/cssselect2/stable/api_reference.html) |
| FontTools | 4.69.1 | [API](https://fonttools.readthedocs.io/en/stable/) |
| Brotli | 1.2.1 | [Upstream](https://github.com/google/brotli) |
| Pillow | 13.0.0 | [Deprecations](https://pillow.readthedocs.io/en/stable/deprecations.html) |
| Ruff | 0.17.6 | [Rules](https://docs.astral.sh/ruff/rules/) |
| ty | 1.3.0 | [Documentation](https://docs.astral.sh/ty/) |
| pytest | 9.2.0 | [Deprecations](https://docs.pytest.org/en/stable/deprecations.html) |
| Hypothesis | 6.170.36 | [Documentation](https://hypothesis.readthedocs.io/en/latest/) |
| Memray | 1.21.0 | [Documentation](https://bloomberg.github.io/memray/) |
| GitHub Actions | checkout 7.0.1, setup-uv 10.4.2, setup-java 6.3.0 | [checkout](https://github.com/actions/checkout/releases/latest), [setup-uv](https://github.com/astral-sh/setup-uv/releases/latest), [setup-java](https://github.com/actions/setup-java/releases/latest) |
| Java | 27.0.1.1 | [Homebrew](https://formulae.brew.sh/formula/openjdk), [Temurin](https://adoptium.net/support/) |

The validator stays at 5.3.0. [EPUBCheck 5.4.0](https://github.com/w3c/epubcheck/releases/tag/v5.4.0) targets EPUB 3.4 Candidate Recommendation rules; changing the conformance target requires explicit authorization.

Python download metadata: [official standalone build 20261208](https://github.com/astral-sh/python-build-standalone/releases/tag/20261208), [uv download override](https://docs.astral.sh/uv/reference/environment/#uv_python_downloads_json_url). The fallback catalog is checked against the official asset digests.

## References

Previously verified 2026-12-10: [EPUBCheck 5.3.0](https://github.com/w3c/epubcheck/releases/tag/v5.3.0), [EPUB 3.3](https://www.w3.org/TR/epub-33/).
