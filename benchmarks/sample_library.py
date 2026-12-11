import argparse
import hashlib
import json
import subprocess
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from benchmarks.acceptance_guard import require_assertions
from benchmarks.external_samples import verified_bytes
from benchmarks.migration_oracle import verify_epub3_metadata, verify_migration
from benchmarks.reference_validation import verify
from epubkit.book.archive import member_digest
from epubkit.book.package import etree
from epubkit.models import EditRequest, EPUBError, MetadataReplace
from epubkit.samples import sample_root
from epubkit.transaction import execute
from epubkit.validation import validate

require_assertions()

ROOT = sample_root()


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def inventory(path: Path) -> tuple[str, dict[str, str], ElementTree.Element]:
    with ZipFile(path) as archive:
        container = ElementTree.fromstring(archive.read("META-INF/container.xml"))
        rootfile = container.find(".//{*}rootfile")
        assert rootfile is not None
        package = rootfile.attrib["full-path"]
        opf = ElementTree.fromstring(archive.read(package))
        infos = archive.infolist()
        assert len(infos) == len({info.filename for info in infos})
        members = {
            info.filename: member_digest(archive, info.filename)
            for info in infos
            if not info.is_dir()
        }
        return package, members, opf


def exercise(path: Path, output: Path, reference_jar: Path | None = None) -> dict:
    before = digest(path)
    report: dict = {"source_sha256": before, "status": "unrun"}
    start = perf_counter()
    try:
        accepted, validation = validate(path)
        report.update(input_valid=accepted, input_validation=validation)
        if not accepted:
            report["status"] = "input_invalid"
            return report
        package, original, opf = inventory(path)
        version = opf.attrib["version"]
        title = opf.findtext(".//{http://purl.org/dc/elements/1.1/}title")
        assert title
        operations = (
            []
            if version == "2.0"
            else [
                MetadataReplace(
                    operation="metadata.replace",
                    field="title",
                    expected=title,
                    value=title + " (acceptance copy)",
                )
            ]
        )
        result = execute(
            EditRequest(
                source=str(path),
                output=str(output),
                source_sha256=before,
                operations=list(operations),
            )
        )
        assert result.published and result.validated and result.version == "3.0"
        assert result.target_standard == "EPUB 3.3"
        assert not (result.validation or {}).get("baseline_errors_preserved")
        output_valid, output_validation = validate(output)
        report.update(output_sha256=digest(output), output_validation=output_validation)
        assert output_valid, output_validation
        if reference_jar is not None:
            reference = verify(reference_jar, output)
            report["reference_output_validation"] = reference
            assert reference["accepted"], reference
        candidate_package, candidate, changed = inventory(output)
        assert changed.attrib["version"] == "3.0"
        assert changed.findtext(".//{http://purl.org/dc/elements/1.1/}title") == (
            title if version == "2.0" else title + " (acceptance copy)"
        )
        assert candidate_package == package
        differences = {
            name
            for name in original.keys() | candidate.keys()
            if original.get(name) != candidate.get(name)
        }
        report["changed_members"] = sorted(differences)
        if version == "3.0":
            assert differences == {package}
            with ZipFile(path) as old_archive, ZipFile(output) as new_archive:
                verify_epub3_metadata(
                    old_archive.read(package), new_archive.read(package), title
                )
        else:
            assert all(member in candidate for member in original if member != package)
            report["migration_changed_original_members"] = sorted(
                member
                for member in original
                if member != package and candidate[member] != original[member]
            )
            verify_migration(path, output, package, differences)
            assert any(
                "nav" in item.attrib.get("properties", "").split()
                for item in changed.findall(".//{*}manifest/{*}item")
            )
        report["status"] = "strict"
    except EPUBError as exc:
        report.update(status="blocked", code=exc.code, details=exc.details)
    except (
        AssertionError,
        OSError,
        ValueError,
        BadZipFile,
        ElementTree.ParseError,
        etree.XMLSyntaxError,
        KeyError,
        subprocess.TimeoutExpired,
    ) as exc:
        report.update(status="failed", message=str(exc))
    finally:
        report["source_unchanged"] = digest(path) == before
        report["seconds"] = perf_counter() - start
        if not report["source_unchanged"]:
            report["status"] = "failed"
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--reference-jar", type=Path)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--external-dir", type=Path)
    args = parser.parse_args()
    if args.strict and args.reference_jar is None:
        parser.error("--strict requires --reference-jar for EPUB 3.3 output validation")
    jar = args.reference_jar.resolve(strict=True) if args.reference_jar else None
    if args.output_dir is not None:
        args.output_dir.mkdir(parents=True, exist_ok=False)
    manifest = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
    inputs = [(entry["path"], ROOT / entry["path"]) for entry in manifest["samples"]]
    if args.external_dir is not None:
        external = json.loads((ROOT / "external-manifest.json").read_text())
        for entry in external["samples"]:
            path = args.external_dir / entry["path"]
            with path.open("rb") as stream:
                verified_bytes(stream.read(entry["bytes"] + 1), entry)
            inputs.append(("external/" + entry["path"], path))
    rows = []
    with (
        TemporaryDirectory()
        if args.output_dir is None
        else nullcontext(args.output_dir)
    ) as temporary:
        for index, (name, path) in enumerate(inputs):
            output = Path(temporary) / f"{index}.epub"
            result = {"sample": name, **exercise(path, output, jar)}
            rows.append(result)
            print(json.dumps(result, ensure_ascii=False), flush=True)
    if args.strict and any(row["status"] != "strict" for row in rows):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
