import shutil
import subprocess
import sys
from importlib import import_module
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import NotRequired, TypedDict
from zipfile import BadZipFile

from epubkit.models import EPUBError
from epubkit.validation import EPUBCHECK_MIN_VERSION, EPUBCHECK_POLICY, detected_epubcheck_version

RUNTIME = frozendict(
    {
        "pydantic": "pydantic",
        "typer": "typer",
        "lxml": "lxml.etree",
        "tinycss2": "tinycss2",
        "cssselect2": "cssselect2",
        "fonttools": "fontTools.ttLib",
        "brotli": "brotli",
        "pillow": "PIL.Image",
    }
)
DEVELOPMENT = ("ruff", "ty", "pytest", "hypothesis", "memray", "jsonschema")


def installed(name: str) -> str | None:
    try:
        return version(name)
    except PackageNotFoundError:
        return None


class CommandVersion(TypedDict, closed=True):
    available: bool
    version: NotRequired[str | None]
    error: NotRequired[str]
    detected_version: NotRequired[str | None]


def command_version(path: str | None, args: list[str]) -> CommandVersion:
    if path is None:
        return {"available": False, "version": None}
    try:
        result = subprocess.run(
            [path, *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=15,
            check=False,
            text=True,
            errors="replace",
        )
        return {"available": result.returncode == 0, "version": result.stdout.strip()[:2000]}
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"available": False, "error": str(exc)}


def smoke_test() -> dict[str, object]:
    from epubkit.book.archive import path_digest
    from epubkit.engine import inspect_book, query_book
    from epubkit.models import CreateChapter, CreateRequest, QueryRequest
    from epubkit.publication.build import create

    with TemporaryDirectory() as temporary:
        root = Path(temporary)
        source = root / "chapter.txt"
        source.write_text("EPUBKit smoke test 猫", encoding="utf-8")
        output = root / "test.epub"
        result = create(
            CreateRequest(
                operation="publication.create",
                output=str(output),
                title="Smoke test",
                language="en",
                chapters=[
                    CreateChapter(
                        title="Chapter",
                        source=str(source),
                        sha256=path_digest(source),
                        format="txt",
                    )
                ],
            )
        )
        inspection = inspect_book(output)
        query = query_book(QueryRequest(source=str(output), text="猫"))
        return {
            "passed": result.validated and inspection.version == "3.0" and len(query.matches) == 1
        }


def doctor(smoke: bool = False) -> dict[str, object]:
    packages = {name: installed(name) for name in RUNTIME}
    imports = {}
    for name, module in RUNTIME.items():
        try:
            import_module(module)
            imports[name] = True
        except ImportError, OSError, RuntimeError, ValueError:
            imports[name] = False
    commands = {name: shutil.which(name) for name in ("brew", "uv", "epubcheck", "java")}
    versions = {
        "uv": command_version(commands["uv"], ["--version"]),
        "epubcheck": command_version(commands["epubcheck"], ["--version"]),
        "java": command_version(commands["java"], ["-version"]),
    }
    checker_version = detected_epubcheck_version(str(versions["epubcheck"].get("version", "")))
    versions["epubcheck"]["detected_version"] = checker_version
    checker_ok = checker_version is not None
    python_ok = sys.version_info[:3] >= (3, 15, 3)
    isolated = sys.prefix != sys.base_prefix
    ready = (
        python_ok
        and isolated
        and all(packages.values())
        and all(imports.values())
        and bool(versions["epubcheck"]["available"])
        and checker_ok
    )
    smoke_result = None
    if smoke and ready:
        try:
            smoke_result = smoke_test()
        except (EPUBError, OSError, ValueError, RuntimeError, BadZipFile) as exc:
            smoke_result = {"passed": False, "error": str(exc)}
        ready = ready and bool(smoke_result["passed"])
    elif smoke:
        smoke_result = {"passed": False, "error": "Runtime prerequisites are not ready"}
    return {
        "ready": ready,
        "python": sys.version,
        "python_supported": python_ok,
        "executable": sys.executable,
        "prefix": sys.prefix,
        "isolated": isolated,
        "commands": commands,
        "command_versions": versions,
        "epubcheck_required_version": EPUBCHECK_POLICY,
        "epubcheck_min_version": EPUBCHECK_MIN_VERSION,
        "epubcheck_supported": checker_ok,
        "packages": packages,
        "imports": imports,
        "development_packages": {name: installed(name) for name in DEVELOPMENT},
        "smoke": smoke_result,
    }
