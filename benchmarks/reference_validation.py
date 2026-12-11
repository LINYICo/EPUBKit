import argparse
import hashlib
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from epubkit.samples import sample_root

ROOT = sample_root()
VERSION = "5.3.0"


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify(jar: Path, source: Path) -> dict[str, object]:
    before = digest(source)
    with TemporaryDirectory() as temporary:
        report = Path(temporary) / "report.json"
        process = subprocess.run(
            ["java", "-jar", str(jar), "--json", str(report), str(source)],
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
        data = json.loads(report.read_text(encoding="utf-8"))
    actual = data["checker"]["checkerVersion"]
    if actual not in {VERSION, "EPUBCheck " + VERSION, "EPUBCheck v" + VERSION}:
        raise ValueError(f"Wrong reference validator: {actual}")
    messages = data["messages"]
    accepted = process.returncode == 0 and all(
        str(message["severity"]).lower() in {"info", "warning", "usage", "hint"}
        for message in messages
    )
    unchanged = digest(source) == before
    return {
        "path": (
            source.relative_to(ROOT).as_posix()
            if source.is_relative_to(ROOT)
            else source.name
        ),
        "sha256": before,
        "validator": actual,
        "exit_code": process.returncode,
        "accepted": accepted and unchanged,
        "source_unchanged": unchanged,
        "messages": messages,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("jar", type=Path)
    args = parser.parse_args()
    entries = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
    accepted = True
    for entry in entries["samples"]:
        if entry.get("upstream_expected") not in {"valid", "warning"}:
            continue
        row = verify(args.jar.resolve(strict=True), ROOT / entry["path"])
        print(json.dumps(row, ensure_ascii=False), flush=True)
        accepted &= row["accepted"] is True
    if not accepted:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
