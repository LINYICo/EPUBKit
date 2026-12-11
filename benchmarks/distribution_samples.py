import argparse
import hashlib
import tarfile
from pathlib import Path
from zipfile import ZipFile

from benchmarks.acceptance_guard import require_assertions
from epubkit.samples import sample_root

require_assertions()


def expected_files() -> dict[str, str]:
    root = sample_root()
    return {
        f"epubkit/samples/{path.relative_to(root).as_posix()}": hashlib.sha256(
            path.read_bytes()
        ).hexdigest()
        for path in root.rglob("*")
        if path.is_file() and "__pycache__" not in path.parts
    }


def verify_distributions(directory: Path) -> None:
    expected = expected_files()
    wheels = list(directory.glob("*.whl"))
    sdists = list(directory.glob("*.tar.gz"))
    assert len(wheels) == len(sdists) == 1
    assert any(path.endswith(".epub") for path in expected)
    with ZipFile(wheels[0]) as wheel:
        assert set(expected) <= set(wheel.namelist())
        for path, digest in expected.items():
            assert hashlib.sha256(wheel.read(path)).hexdigest() == digest
    with tarfile.open(sdists[0]) as sdist:
        names = {
            name.split("/src/", 1)[1]: name
            for name in sdist.getnames()
            if "/src/" in name
        }
        assert set(expected) <= names.keys()
        for path, digest in expected.items():
            stream = sdist.extractfile(names[path])
            assert stream is not None
            with stream:
                assert hashlib.sha256(stream.read()).hexdigest() == digest
    print(f"Verified {len(expected)} packaged sample resources in wheel and sdist")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    verify_distributions(parser.parse_args().directory)


if __name__ == "__main__":
    main()
