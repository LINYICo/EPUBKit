import json
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

from epubkit.book.archive import path_digest
from epubkit.draft import (
    DraftChapterPut,
    DraftCreate,
    DraftEdit,
    DraftMetadata,
    DraftQuery,
    create_draft,
    edit_draft,
    query_draft,
)
from epubkit.models import ChapterMerge, ChapterSplit, CreateChapter


def main() -> None:
    with TemporaryDirectory() as temporary:
        root = Path(temporary)
        source = root / "book.epubkit"
        text = root / "chapter.txt"
        text.write_text("Synthetic draft chapter 猫.\n" * 1000, encoding="utf-8")
        digest = path_digest(text)
        create_draft(
            DraftCreate(
                operation="draft.create",
                output=str(source),
                metadata=DraftMetadata(title="Benchmark", language="en"),
            )
        )
        order = [f"chapter-{index}" for index in range(50)]
        edit_draft(
            DraftEdit(
                operation="draft.edit",
                source=str(source),
                expected_revision=0,
                operations=[
                    DraftChapterPut(
                        operation="draft.chapter_put",
                        id=name,
                        chapter=CreateChapter(
                            title=name,
                            source=str(text),
                            sha256=digest,
                            format="txt",
                            filename=name + ".xhtml",
                        ),
                    )
                    for name in order
                ],
            )
        )
        first = "EPUB/text/chapter-0.xhtml"
        second = "EPUB/text/split.xhtml"

        def resource_digest(resource: str) -> str:
            result = query_draft(
                DraftQuery(
                    operation="draft.query",
                    source=str(source),
                    kind="text",
                    resource=resource,
                    text_limit=1,
                )
            )
            return str(result["sha256"])

        split_times = []
        merge_times = []
        for repetition in range(5):
            revision = 1 + 2 * repetition
            split = DraftEdit(
                operation="draft.edit",
                source=str(source),
                expected_revision=revision,
                operations=[
                    ChapterSplit(
                        operation="chapter.split",
                        resource=first,
                        expected_sha256=resource_digest(first),
                        expected_order=order,
                        boundary=500,
                        destination=second,
                        id="split",
                        title="Split",
                    )
                ],
            )
            start = perf_counter()
            edit_draft(split)
            split_times.append(perf_counter() - start)
            merge = DraftEdit(
                operation="draft.edit",
                source=str(source),
                expected_revision=revision + 1,
                operations=[
                    ChapterMerge(
                        operation="chapter.merge",
                        resource=first,
                        expected_sha256=resource_digest(first),
                        following=second,
                        following_sha256=resource_digest(second),
                        expected_order=[order[0], "split", *order[1:]],
                    )
                ],
            )
            start = perf_counter()
            edit_draft(merge)
            merge_times.append(perf_counter() - start)
        summary = query_draft(DraftQuery(operation="draft.query", source=str(source)))
        assert summary["chapter_count"] == 50 and summary["revision"] == 11
        print(
            json.dumps(
                {
                    "chapters": 50,
                    "repetitions": 5,
                    "database_bytes": source.stat().st_size,
                    "split_median_seconds": median(split_times),
                    "merge_median_seconds": median(merge_times),
                    "split_seconds": split_times,
                    "merge_seconds": merge_times,
                }
            )
        )


if __name__ == "__main__":
    main()
