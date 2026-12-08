import shutil
import sys
from importlib.metadata import PackageNotFoundError, version


def doctor() -> dict[str, object]:
    packages = {}
    for name in ("pydantic", "typer", "lxml", "tinycss2", "cssselect2", "fonttools", "brotli", "pillow"):
        try:
            packages[name] = version(name)
        except PackageNotFoundError:
            packages[name] = None
    return {
        "python": sys.version,
        "executable": sys.executable,
        "commands": {name: shutil.which(name) for name in ("brew", "uv", "epubcheck", "java")},
        "packages": packages,
    }
