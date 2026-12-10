import json
import subprocess
import sys
from importlib import import_module
from importlib.util import find_spec
from pathlib import Path
from statistics import median, quantiles
from tempfile import TemporaryDirectory
from time import perf_counter

from epubkit.book.archive import path_digest
from epubkit.engine import inspect_book, query_book
from epubkit.models import (
    CreateChapter,
    CreateRequest,
    EditRequest,
    MetadataReplace,
    QueryRequest,
)
from epubkit.transaction import execute


def main() -> None:
    builder = import_module(
        "epubkit.publication.build"
        if find_spec("epubkit.publication") is not None
        else "epubkit.tools.publication"
    )
    with TemporaryDirectory() as temporary:
        root = Path(temporary)
        chapter = root / "chapter.txt"
        chapter.write_text(
            ("Synthetic chapter 猫 repeated text.\n" * 1000), encoding="utf-8"
        )
        digest = path_digest(chapter)
        book = root / "sample.epub"
        builder.build_publication(
            CreateRequest(
                operation="publication.create",
                output=str(book),
                title="Benchmark",
                language="en",
                chapters=[
                    CreateChapter(
                        title=f"Chapter {index}",
                        source=str(chapter),
                        sha256=digest,
                        format="txt",
                    )
                    for index in range(50)
                ],
            ),
            book,
        )
        metrics: dict[str, object] = {}
        for kind in (
            "inspect",
            "content",
            "content_late",
            "content_absent",
            "references",
        ):
            times = []
            for _ in range(7):
                start = perf_counter()
                if kind == "inspect":
                    inspect_book(book)
                else:
                    query_book(
                        QueryRequest(
                            source=str(book),
                            kind="references" if kind == "references" else "content",
                            text=(
                                "absent sentinel"
                                if kind == "content_absent"
                                else "猫"
                                if kind != "references"
                                else None
                            ),
                            offset=45_000 if kind == "content_late" else 0,
                        )
                    )
                times.append(perf_counter() - start)
            metrics[kind] = {
                "median_seconds": median(times),
                "p95_seconds": quantiles(times, n=20, method="inclusive")[-1],
            }
        startup = []
        for _ in range(7):
            start = perf_counter()
            subprocess.run(
                [sys.executable, "-m", "epubkit", "--help"],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=30,
            )
            startup.append(perf_counter() - start)
        metrics["cli_help"] = {
            "median_seconds": median(startup),
            "p95_seconds": quantiles(startup, n=20, method="inclusive")[-1],
        }
        start = perf_counter()
        result = execute(
            EditRequest(
                source=str(book),
                output=str(root / "edited.epub"),
                source_sha256=path_digest(book),
                operations=[
                    MetadataReplace(field="title", expected="Benchmark", value="Edited")
                ],
            )
        )
        metrics["edit_seconds_with_epubcheck"] = perf_counter() - start
        print(
            json.dumps(
                {
                    "chapters": 50,
                    "paragraphs_per_chapter": 1001,
                    "archive_bytes": book.stat().st_size,
                    "validated": result.validated,
                    "metrics": metrics,
                },
                ensure_ascii=False,
            )
        )


if __name__ == "__main__":
    main()
