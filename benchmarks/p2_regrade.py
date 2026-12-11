import argparse
import hashlib
import io
import json
import re
from collections import Counter
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

from fontTools.ttLib import TTFont

from epubkit.models import EPUBError
from epubkit.validation import validate

NS = "{http://www.w3.org/1999/xhtml}"
OPF = "{http://www.idpf.org/2007/opf}"
DC = "{http://purl.org/dc/elements/1.1/}"
CHAPTER = "EPUB/text/chapter.xhtml"
SECOND = "EPUB/text/part-two.xhtml"
MAX_BYTES = 8 * 1024**2
TASKS = {f"A{number:02d}" for number in range(1, 16)}


def sha(path: Path) -> str:
    assert path.is_file() and not path.is_symlink()
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def contents(path: Path) -> dict[str, bytes]:
    assert path.is_file() and not path.is_symlink()
    with ZipFile(path) as archive:
        infos = archive.infolist()
        assert len(infos) == len({info.filename for info in infos})
        assert sum(info.file_size for info in infos) <= MAX_BYTES
        return {info.filename: archive.read(info) for info in infos}


def xml(data: bytes) -> ET.Element:
    assert b"<!DOCTYPE" not in data.upper() and b"<!ENTITY" not in data.upper()
    return ET.fromstring(data)


def canonical(node: ET.Element) -> str:
    return ET.canonicalize(ET.tostring(node, encoding="unicode"), strip_text=False)


def package(book: dict[str, bytes]) -> tuple[str, ET.Element]:
    root = xml(book["META-INF/container.xml"]).find(".//{*}rootfile")
    assert root is not None
    name = root.attrib["full-path"]
    return name, xml(book[name])


def reading_order(name: str, opf: ET.Element) -> list[str]:
    manifest = {
        item.attrib["id"]: item.attrib["href"]
        for item in opf.findall(f"{OPF}manifest/{OPF}item")
    }
    parent = PurePosixPath(name).parent
    return [
        str(parent / manifest[item.attrib["idref"]])
        for item in opf.findall(f"{OPF}spine/{OPF}itemref")
    ]


def links(book: dict[str, bytes], name: str, opf: ET.Element) -> list[tuple[str, str]]:
    nav = next(
        item
        for item in opf.findall(f"{OPF}manifest/{OPF}item")
        if "nav" in item.attrib.get("properties", "").split()
    )
    path = PurePosixPath(name).parent / nav.attrib["href"]
    toc = next(
        node
        for node in xml(book[str(path)]).iter(NS + "nav")
        if node.attrib.get("{http://www.idpf.org/2007/ops}type") == "toc"
    )
    return [
        (str(path.parent / node.attrib["href"]), "".join(node.itertext()).strip())
        for node in toc.iter(NS + "a")
    ]


def transcript(path: Path) -> list[tuple[dict, dict]]:
    result = []
    for line in path.read_text(encoding="utf-8").splitlines():
        event = json.loads(line)
        item = event.get("item", {})
        if (
            event.get("type") != "item.completed"
            or item.get("type") != "mcp_tool_call"
            or item.get("server") != "epubkit"
        ):
            continue
        response = item.get("result") or {}
        if response.get("is_error") or response.get("isError"):
            continue
        for part in response.get("content", []):
            try:
                value = json.loads(part.get("text", ""))
            except ValueError, TypeError:
                continue
            if isinstance(value, dict):
                result.append((item, value))
    return result


def request(item: dict) -> dict:
    return item.get("arguments", {}).get("request", {})


def check_preview(calls: list[tuple[dict, dict]], output: Path) -> bool:
    output_digest = sha(output)
    for index, (item, result) in enumerate(calls):
        plan = request(item)
        if plan.get("operation") != "transaction.prepare":
            continue
        if not any(q.get("kind") == "metadata" for q in plan.get("staged_queries", [])):
            continue
        staged = result.get("staged_results") or []
        title = False
        for page in staged:
            for node in page.get("nodes", []):
                if node.get("tag") == DC + "title" and node.get("markup"):
                    title |= xml(node["markup"].encode()).text == "Preview reviewed"
        preview = result.get("preview") or {}
        if not title or preview.get("candidate_sha256") != output_digest:
            continue
        for call, reply in calls[index + 1 :]:
            commit = request(call)
            if (
                commit.get("operation") == "transaction.commit"
                and commit.get("output") == "result.epub"
                and bool(preview.get("token"))
                and bool(preview.get("manifest_sha256"))
                and commit.get("token") == preview.get("token")
                and commit.get("manifest_sha256") == preview.get("manifest_sha256")
                and reply.get("published") is True
            ):
                return True
    return False


def check_revision(calls: list[tuple[dict, dict]]) -> bool:
    revision = None
    for item, result in calls:
        plan = request(item)
        operation = plan.get("operation")
        if operation in {"draft.create", "draft.edit", "draft.restore", "draft.undo"}:
            revision = None
        elif (
            operation == "draft.query"
            and plan.get("source") == "book.epubkit"
            and type(result.get("revision")) is int
        ):
            revision = result["revision"]
        elif (
            operation == "draft.publish"
            and result.get("published") is True
            and plan.get("source") == "book.epubkit"
            and plan.get("output") == "result.epub"
            and revision is not None
            and plan.get("expected_revision") == revision
        ):
            return True
    return False


def complete_pages(
    calls: list[tuple[dict, dict]], kind: str, count: int
) -> bool:
    pages = set()
    for item, result in calls:
        plan = request(item)
        if item.get("tool") != "query" or plan.get("source") != "book.epub":
            continue
        pairs = (
            zip(plan.get("queries", []), result.get("results", []))
            if plan.get("operation") == "query.batch"
            else [(plan, result)]
        )
        for query, page in pairs:
            if query.get("kind") != kind or query.get("resource") is not None:
                continue
            if kind not in page or "next_offset" not in page:
                continue
            start = query.get("offset", 0)
            size = len(page[kind])
            end = start + size
            if 0 <= start < end <= count and page["next_offset"] == (
                end if end < count else None
            ):
                pages.add((start, end))
    reachable = {0}
    for start, end in sorted(pages):
        if start in reachable:
            reachable.add(end)
    return count in reachable


def registered_assignments(plan: dict, scores: list[dict]) -> list[dict]:
    rows = plan.get("cases", plan.get("runs", []))
    ids = [row["id"] for row in rows]
    cells = {(row["task"], row["replicate"]) for row in rows}
    expected = {(task, replica) for task in TASKS for replica in range(1, 4)}
    if len(ids) != len(expected) or len(set(ids)) != len(ids) or cells != expected:
        raise ValueError("Incomplete or duplicated registered P2 assignment matrix")
    score_ids = [row["id"] for row in scores]
    if len(set(score_ids)) != len(score_ids) or set(score_ids) - set(ids):
        raise ValueError("Duplicate or unregistered score")
    return rows


def extra_checks(
    row: dict, work: Path, calls: list[tuple[dict, dict]], manual: dict
) -> None:
    task = row["task"]
    for name, expected in row["files"].items():
        path = work / name
        assert path.resolve().is_relative_to(work.resolve())
        assert sha(path) == expected, f"modified input: {name}"
    actual_paths = {
        path.relative_to(work).as_posix()
        for path in work.rglob("*")
        if path.is_file() or path.is_symlink()
    }
    if task in {"A01", "A14", "A15"}:
        assert actual_paths == set(row["files"]), "unexpected workspace output"
        if task == "A01":
            book = contents(work / "book.epub")
            name, opf = package(book)
            counts = {
                "spine": len(reading_order(name, opf)),
                "navigation": len(links(book, name, opf)),
                "resources": len(opf.findall(f"{OPF}manifest/{OPF}item")),
            }
            for kind, count in counts.items():
                assert complete_pages(calls, kind, count), f"incomplete {kind} pages"
        return
    expected_paths = set(row["files"]) | {"result.epub"}
    if task == "A10":
        expected_paths.add("book.epubkit")
    assert actual_paths == expected_paths, "unexpected workspace output"
    source = contents(work / "book.epub")
    output = work / "result.epub"
    book = contents(output)
    accepted, report = validate(output)
    assert accepted, report
    name, opf = package(book)
    if task == "A06":
        assert set(book) == set(source) | {SECOND}
        assert reading_order(name, opf) == [CHAPTER, SECOND]
        assert links(book, name, opf) == [(CHAPTER, "Chapter"), (SECOND, "Part two")]
        original = xml(source[CHAPTER]).find(NS + "body")
        first = xml(book[CHAPTER]).find(NS + "body")
        second = xml(book[SECOND]).find(NS + "body")
        assert original is not None and first is not None and second is not None
        assert len(first) == 2
        assert [canonical(node) for node in [*first, *second]] == [
            canonical(node) for node in original
        ]
        assert xml(book[SECOND]).findtext(f"{NS}head/{NS}title") == "Part two"
    elif task in {"A09", "A10"}:
        expected_title = "Local fixture" if task == "A09" else "Local draft"
        assert opf.findtext(f"{OPF}metadata/{DC}title") == expected_title
        chapter = (
            "EPUB/text/chapter-0001.xhtml"
            if task == "A09"
            else "EPUB/text/chapter.xhtml"
        )
        assert reading_order(name, opf) == [chapter]
        assert opf.findtext(f"{OPF}metadata/{DC}language") == "en"
        assert links(book, name, opf) == [(chapter, "Local chapter")]
        document = xml(book[chapter])
        assert document.findtext(f"{NS}head/{NS}title") == "Local chapter"
        body = document.find(NS + "body")
        assert body is not None
        text = [" ".join("".join(node.itertext()).split()) for node in body]
        expected = [
            line.strip()
            for line in (work / "chapter.txt").read_text().splitlines()
            if line.strip()
        ]
        assert text in (expected, ["Local chapter", *expected]), "changed chapter text"
        manifest = {
            str(PurePosixPath(name).parent / item.attrib["href"])
            for item in opf.findall(f"{OPF}manifest/{OPF}item")
        }
        assert set(book) == manifest | {name, "mimetype", "META-INF/container.xml"}
        if task == "A10":
            assert (work / "book.epubkit").is_file()
            assert check_revision(calls), "revision not re-queried before publish"
    elif task == "A07":
        assert set(book) == (
            set(source) - {"EPUB/styles/main.css"} | {"EPUB/styles/reading.css"}
        )
    else:
        assert set(book) == set(source), "unexpected EPUB member"
        if task == "A08":
            path = next(name for name in book if name.endswith(".ttf"))
            with TTFont(io.BytesIO(book[path])) as font:
                cmap = font.getBestCmap()
            assert cmap is not None
            assert set(map(ord, "ABC 猫 éContents Chapter Book")) <= set(cmap)
        if task == "A11":
            assert manual.get("no_accessibility_certification") is True, (
                "human transcript review required for certification claim"
            )
        if task == "A12":
            assert check_preview(calls, output), "staged metadata not verified"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("session", type=Path)
    parser.add_argument("assignments", type=Path)
    parser.add_argument("old_scores", type=Path)
    parser.add_argument("--manual-review", type=Path)
    args = parser.parse_args()
    plan = json.loads(args.assignments.read_text())
    scores = [json.loads(line) for line in args.old_scores.read_text().splitlines()]
    assignments = registered_assignments(plan, scores)
    indexed = {row["id"]: row for row in scores}
    manual = json.loads(args.manual_review.read_text()) if args.manual_review else {}
    trace_counts = Counter(
        row.get("observation", {}).get("transcript_sha256") for row in scores
    )
    failed = False
    for row in assignments:
        identity = row["id"]
        outcome = {"id": identity, "task": row["task"], "status": "ungraded"}
        try:
            assert re.fullmatch(r"book-[0-9a-f]{32}", identity)
            old = indexed[identity]
            assert old["status"] == "pass" and old["source_safe"] is True
            obs = old["observation"]
            assert obs["model"] == plan["model"]
            assert not obs["leaks"] and "SKILL.md" in obs["opened"]
            path = args.session / "transcripts" / f"{identity}.log"
            raw_sha = sha(path)
            assert raw_sha == obs["transcript_sha256"]
            assert trace_counts[raw_sha] == 1, "duplicate transcript digest"
            assert old["task"] == row["task"] and old["replicate"] == row["replicate"]
            assert old["returncode"] == 0 and old["trace_verified"] is True
            review = manual.get(identity, {})
            if review.get("transcript_sha256") != raw_sha:
                review = {}
            extra_checks(
                row, args.session / "projects" / identity, transcript(path), review
            )
            outcome["status"] = "supplemental_pass"
        except (
            AssertionError,
            OSError,
            KeyError,
            ValueError,
            StopIteration,
            BadZipFile,
            EPUBError,
            ET.ParseError,
            TypeError,
        ) as exc:
            outcome["reason"] = str(exc) or type(exc).__name__
            failed = True
        print(json.dumps(outcome, ensure_ascii=False), flush=True)
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
