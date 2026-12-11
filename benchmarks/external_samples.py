import argparse
import hashlib
import json
from pathlib import Path
from urllib.request import urlopen

from epubkit.samples import sample_root


def verified_bytes(data: bytes, entry: dict) -> bytes:
    if (
        len(data) != entry["bytes"]
        or hashlib.sha256(data).hexdigest() != entry["sha256"]
    ):
        raise ValueError(f"Unregistered bytes for {entry['path']}")
    return data


def main() -> None:
    parser = argparse.ArgumentParser()
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--source-dir", type=Path)
    source.add_argument("--download", action="store_true")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    manifest = json.loads((sample_root() / "external-manifest.json").read_text())
    entries = manifest["samples"]
    files = {}
    for entry in entries:
        if args.source_dir is not None:
            with (args.source_dir / entry["path"]).open("rb") as stream:
                data = stream.read(entry["bytes"] + 1)
        else:
            with urlopen(entry["url"], timeout=60) as stream:
                data = stream.read(entry["bytes"] + 1)
        files[entry["path"]] = verified_bytes(data, entry)
    args.output.mkdir(parents=True, exist_ok=False)
    for name, data in files.items():
        (args.output / name).write_bytes(data)
    (args.output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"Verified and copied {len(files)} pinned external EPUBs")


if __name__ == "__main__":
    main()
