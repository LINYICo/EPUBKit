import argparse
import json
from contextlib import AbstractContextManager, nullcontext
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from time import perf_counter_ns, process_time_ns

from benchmarks.cli_profile import prepare
from epubkit.book.archive import path_digest
from epubkit.draft import DraftEdit, DraftQuery, edit_draft, query_draft
from epubkit.engine import query_book
from epubkit.models import EditRequest, QueryRequest, TextMatch, TextReplace
from epubkit.transaction import execute


def edit_plan(source: Path, mode: str, chapters: int, edits: int) -> list[TextReplace]:
    operations = []
    for index in range(chapters):
        request = QueryRequest(
            source=str(source),
            kind="content",
            resource=f"EPUB/text/chapter-{index}.xhtml",
            text="猫",
            limit=edits,
        )
        if mode == "draft":
            result = query_draft(
                DraftQuery(
                    operation="draft.query",
                    source=str(source),
                    kind="native",
                    native=request,
                )
            )
            raw = result["matches"]
            assert isinstance(raw, list)
            matches = [TextMatch.model_validate(row) for row in raw]
        else:
            matches = query_book(request).matches
        if len(matches) != edits:
            raise RuntimeError("Unexpected synthetic fixture")
        for match in matches:
            operations.append(
                TextReplace(
                    operation="content.replace_text",
                    target=match.target,
                    slot_sha256=match.slot_sha256,
                    offset=match.offset,
                    expected=match.expected,
                    value="犬",
                )
            )
    return operations


def measure(
    mode: str,
    chapters: int,
    paragraphs: int,
    edits: int,
    *,
    allocations: AbstractContextManager[object] | None = None,
) -> dict[str, object]:
    with TemporaryDirectory() as temporary:
        root = Path(temporary) / "fixtures"
        originals = prepare(root, chapter_count=chapters, paragraphs=paragraphs)
        source = root / ("book.epubkit" if mode == "draft" else "book.epub")
        working = root / "edited.epubkit"
        if mode == "draft":
            copyfile(source, working)
        else:
            working = source
        operations = edit_plan(working, mode, chapters, edits)
        with allocations if allocations is not None else nullcontext():
            start, cpu = perf_counter_ns(), process_time_ns()
            if mode == "draft":
                result = edit_draft(
                    DraftEdit(
                        operation="draft.edit",
                        source=str(working),
                        expected_revision=1,
                        operations=[*operations],
                    )
                )
                if result["revision"] != 2:
                    raise RuntimeError("Unexpected revision")
                output = working
            else:
                output = root / "edited.epub"
                publication = execute(
                    EditRequest(
                        source=str(source),
                        source_sha256=originals[str(source)],
                        output=str(output),
                        operations=[*operations],
                    )
                )
                if not publication.published or not publication.validated:
                    raise RuntimeError("Expected strictly validated publication")
            elapsed, cpu_ns = perf_counter_ns() - start, process_time_ns() - cpu
        for index in range(chapters):
            request = QueryRequest(
                source=str(output),
                kind="content",
                resource=f"EPUB/text/chapter-{index}.xhtml",
                text="犬",
                limit=edits,
            )
            if mode == "draft":
                result = query_draft(
                    DraftQuery(
                        operation="draft.query",
                        source=str(output),
                        kind="native",
                        native=request,
                    )
                )
                matches = result["matches"]
                assert isinstance(matches, list)
            else:
                matches = query_book(request).matches
            if len(matches) != edits:
                raise RuntimeError("Edited text was not preserved")
        if any(path_digest(Path(path)) != value for path, value in originals.items()):
            raise RuntimeError("Original fixture changed")
        return {
            "mode": mode,
            "chapters": chapters,
            "paragraphs_per_chapter": paragraphs,
            "operations": len(operations),
            "wall_ns": elapsed,
            "cpu_ns": cpu_ns,
            "source_bytes": source.stat().st_size,
            "output_bytes": output.stat().st_size,
            "source_preserved": True,
        }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["epub", "draft"])
    parser.add_argument("--chapters", type=int, default=50)
    parser.add_argument("--paragraphs", type=int, default=1000)
    parser.add_argument("--edits", type=int, default=10)
    parser.add_argument("--edit-allocations", type=Path)
    args = parser.parse_args()
    if not (
        1 <= args.chapters <= 100
        and 1 <= args.paragraphs <= 10000
        and 1 <= args.edits <= min(100, args.paragraphs)
        and args.chapters * args.edits <= 1000
    ):
        parser.error("Choose bounded workload sizes")
    allocations = None
    if args.edit_allocations is not None:
        from memray import Tracker

        allocations = Tracker(args.edit_allocations)
    print(
        json.dumps(
            measure(
                args.mode,
                args.chapters,
                args.paragraphs,
                args.edits,
                allocations=allocations,
            )
        )
    )


if __name__ == "__main__":
    main()
