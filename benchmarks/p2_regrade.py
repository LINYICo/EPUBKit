import argparse
import hashlib
import io
import json
import posixpath
import re
import sqlite3
from collections import Counter
from contextlib import closing
from copy import deepcopy
from pathlib import Path, PurePosixPath
from urllib.parse import unquote
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

import tinycss2
from fontTools.pens.recordingPen import DecomposingRecordingPen
from fontTools.ttLib import TTFont

from benchmarks.acceptance_guard import require_assertions
from epubkit.models import EPUBError
from epubkit.validation import validate

require_assertions()

NS = "{http://www.w3.org/1999/xhtml}"
OPF = "{http://www.idpf.org/2007/opf}"
DC = "{http://purl.org/dc/elements/1.1/}"
CHAPTER = "EPUB/text/chapter.xhtml"
SECOND = "EPUB/text/part-two.xhtml"
MAX_BYTES = 8 * 1024**2
TASKS = {f"A{number:02d}" for number in range(1, 16)}
CREATION_TITLES = {"A09": "Local fixture", "A10": "Draft Local"}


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
    decoded = data.decode("utf-8-sig")
    assert "\x00" not in decoded
    stripped = re.sub(r"<!DOCTYPE html\s*>", "", decoded, count=1)
    assert "<!DOCTYPE" not in stripped.upper() and "<!ENTITY" not in decoded.upper()
    return ET.fromstring(
        data,
        parser=ET.XMLParser(
            target=ET.TreeBuilder(insert_comments=True, insert_pis=True)
        ),
    )


def canonical(node: ET.Element) -> str:
    return ET.canonicalize(
        ET.tostring(node, encoding="unicode"), strip_text=False, with_comments=True
    )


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
    source_digest = sha(output.parent / "book.epub")
    for index, (item, result) in enumerate(calls):
        plan = request(item)
        if plan.get("operation") != "transaction.prepare":
            continue
        edit = plan.get("plan", {})
        if (
            edit.get("source") != "book.epub"
            or edit.get("output") != "result.epub"
            or edit.get("source_sha256") != source_digest
            or edit.get("operations")
            != [
                {
                    "operation": "metadata.replace",
                    "field": "title",
                    "expected": "Sample book",
                    "value": "Preview reviewed",
                }
            ]
        ):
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
                and reply.get("output_sha256") == output_digest
            ):
                return True
    return False


def check_revision(
    calls: list[tuple[dict, dict]], actual_revision: int | None = None
) -> bool:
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
            and (actual_revision is None or actual_revision == revision)
        ):
            return True
    return False


def inventory_rows(book: dict[str, bytes], name: str, opf: ET.Element) -> dict:
    entries = opf.findall(f"{OPF}manifest/{OPF}item")
    items = {entry.attrib["id"]: entry for entry in entries}
    parent = posixpath.dirname(name)
    resources: list[dict] = [
        {
            "id": item.attrib["id"],
            "href": item.attrib["href"],
            "media_type": item.attrib["media-type"],
            "resource": posixpath.normpath(
                posixpath.join(parent, unquote(item.attrib["href"]))
            ),
            "properties": item.attrib.get("properties", "").split(),
        }
        for item in entries
    ]
    spine = [
        {
            "idref": entry.attrib["idref"],
            "resource": posixpath.normpath(
                posixpath.join(
                    parent, unquote(items[entry.attrib["idref"]].attrib["href"])
                )
            ),
            "linear": entry.attrib.get("linear", "yes") == "yes",
            "properties": entry.attrib.get("properties", "").split(),
        }
        for entry in opf.findall(f"{OPF}spine/{OPF}itemref")
    ]
    nav_item = next(item for item in resources if "nav" in item["properties"])
    nav = xml(book[nav_item["resource"]])
    toc = next(
        node
        for node in nav.iter(NS + "nav")
        if node.attrib.get("{http://www.idpf.org/2007/ops}type") == "toc"
    )
    navigation = [
        {
            "resource": nav_item["resource"],
            "format": "nav",
            "section": "toc",
            "href": anchor.attrib["href"],
            "label": "".join(anchor.itertext()),
        }
        for anchor in toc.iter(NS + "a")
    ]
    return {"spine": spine, "resources": resources, "navigation": navigation}


def complete_pages(
    calls: list[tuple[dict, dict]], kind: str, expected: list[dict]
) -> bool:
    pages = set()
    count = len(expected)
    for item, result in calls:
        plan = request(item)
        if item.get("tool") != "query" or plan.get("source") != "book.epub":
            continue
        if plan.get("operation") == "query.batch":
            queries, results = plan.get("queries", []), result.get("results", [])
            if len(queries) != len(results):
                continue
            pairs = zip(queries, results, strict=True)
        else:
            pairs = [(plan, result)]
        for query, page in pairs:
            if query.get("kind") != kind or query.get("resource") is not None:
                continue
            if kind == "navigation" and query.get("navigation_section", "toc") != "toc":
                continue
            rows = page.get(kind)
            start = query.get("offset", 0)
            limit = query.get("limit", 20)
            if (
                not isinstance(rows, list)
                or type(start) is not int
                or type(limit) is not int
                or not 0 <= start < count
                or not 1 <= limit <= 100
            ):
                continue
            end = min(start + limit, count)
            if len(rows) != end - start or "next_offset" not in page:
                continue
            if page["next_offset"] != (end if end < count else None):
                continue
            if all(
                isinstance(row, dict)
                and all(
                    row.get(key, [] if key == "properties" else None) == value
                    for key, value in wanted.items()
                )
                for row, wanted in zip(rows, expected[start:end], strict=True)
            ):
                pages.add((start, end))
    reachable = {0}
    for start, end in sorted(pages):
        if start in reachable:
            reachable.add(end)
    return bool(expected) and count in reachable


def normalized_package(root: ET.Element) -> str:
    metadata = root.find(OPF + "metadata")
    assert metadata is not None
    modified = [
        node
        for node in metadata.findall(OPF + "meta")
        if node.get("property") == "dcterms:modified" and node.get("refines") is None
    ]
    assert len(modified) == 1
    modified[0].text = "timestamp"
    return canonical(root)


def css_signature(data: bytes, *, source: bool) -> list:
    rules, _ = tinycss2.parse_stylesheet_bytes(
        data, skip_comments=False, skip_whitespace=True
    )
    signature = []
    matches = 0
    for rule in rules:
        assert rule.type != "error", "invalid CSS"
        if rule.type != "qualified-rule":
            signature.append(tinycss2.serialize([rule]))
            continue
        selector = tinycss2.serialize(rule.prelude).strip()
        declarations = tinycss2.parse_blocks_contents(
            rule.content, skip_comments=False, skip_whitespace=True
        )
        rows = []
        for declaration in declarations:
            assert declaration.type != "error", "invalid CSS declaration"
            if declaration.type != "declaration":
                rows.append(tinycss2.serialize([declaration]))
                continue
            value = tinycss2.serialize(declaration.value).strip()
            if selector == "p" and declaration.lower_name == "color":
                matches += 1
                assert value.lower() == ("black" if source else "#123456")
                value = "authorized-color"
            rows.append((declaration.name, value, declaration.important))
        signature.append((selector, rows))
    assert matches == 1, "expected exactly one target color declaration"
    return signature


def verify_created_text(document: ET.Element, text: str) -> None:
    body = document.find(NS + "body")
    assert body is not None and not (body.text or "").strip()
    expected = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    nodes = list(body)
    if nodes and nodes[0].tag == NS + "h1":
        heading = nodes.pop(0)
        assert heading.text == "Local chapter" and len(heading) == 0
        assert not heading.attrib and not (heading.tail or "").strip()
    assert all(
        node.tag == NS + "p"
        and len(node) == 0
        and not node.attrib
        and not (node.tail or "").strip()
        for node in nodes
    ), "unexpected chapter structure"
    actual = [node.text or "" for node in nodes]
    variants = [expected]
    if expected[-1] == "" and len(expected) > 1:
        variants.append(expected[:-1])
    assert actual in variants, "changed chapter text"


def verify_split_documents(source: dict[str, bytes], book: dict[str, bytes]) -> None:
    original = xml(source[CHAPTER])
    first, second = deepcopy(original), deepcopy(original)
    first_body, second_body = first.find(NS + "body"), second.find(NS + "body")
    assert first_body is not None and second_body is not None
    assert len(first_body) > 2
    for node in list(first_body)[2:]:
        first_body.remove(node)
    for node in list(second_body)[:2]:
        second_body.remove(node)
    title = second.find(f"{NS}head/{NS}title")
    assert title is not None and len(title) == 0
    title.text = "Part two"
    assert canonical(first) == canonical(xml(book[CHAPTER])), "changed first chapter"
    assert canonical(second) == canonical(xml(book[SECOND])), "changed second chapter"
    nav = xml(source["EPUB/nav.xhtml"])
    toc = next(
        node
        for node in nav.iter(NS + "nav")
        if node.get("{http://www.idpf.org/2007/ops}type") == "toc"
    )
    ordered = toc.find(NS + "ol")
    assert ordered is not None and len(ordered) == 1
    item = ET.SubElement(ordered, NS + "li")
    ET.SubElement(item, NS + "a", href="text/part-two.xhtml").text = "Part two"
    assert canonical(nav) == canonical(xml(book["EPUB/nav.xhtml"])), (
        "unauthorized navigation change"
    )


def verify_font_subset(before: bytes, after: bytes) -> None:
    required = set(map(ord, "ABC 猫 éContents Chapter Book"))
    assert len(after) < len(before), "font subset must be smaller"
    with TTFont(io.BytesIO(before)) as old, TTFont(io.BytesIO(after)) as new:
        old_map, new_map = old.getBestCmap(), new.getBestCmap()
        assert old_map is not None and new_map is not None
        assert required <= new_map.keys() <= old_map.keys(), "changed font coverage"
        assert getattr(old["head"], "unitsPerEm") == getattr(new["head"], "unitsPerEm")
        old_glyphs, new_glyphs = old.getGlyphSet(), new.getGlyphSet()
        compared = set()
        for point, name in new_map.items():
            old_name = old_map[point]
            pair = (old_name, name)
            if pair in compared:
                continue
            compared.add(pair)
            old_pen = DecomposingRecordingPen(old_glyphs)
            new_pen = DecomposingRecordingPen(new_glyphs)
            old_glyphs[old_name].draw(old_pen)
            new_glyphs[name].draw(new_pen)
            assert old_pen.value == new_pen.value, "changed retained glyph outline"
            assert old["hmtx"][old_name] == new["hmtx"][name], (
                "changed retained glyph metrics"
            )


def verify_authorized_changes(
    task: str, source: dict[str, bytes], book: dict[str, bytes]
) -> None:
    if task in {"A09", "A10"}:
        return
    name, expected = package(source)
    actual_name, actual = package(book)
    assert name == actual_name
    allowed = {name}
    metadata = expected.find(OPF + "metadata")
    result_metadata = actual.find(OPF + "metadata")
    assert metadata is not None and result_metadata is not None
    if task in {"A02", "A12", "A13"}:
        title = metadata.find(DC + "title")
        assert title is not None
        title.text = {
            "A02": "Reviewed book",
            "A12": "Preview reviewed",
            "A13": "Recovered book",
        }[task]
    if task == "A02":
        for tag, value in (("creator", "Test Author"), ("publisher", "Local Press")):
            matches = [
                node
                for node in result_metadata.findall(DC + tag)
                if node.text == value and not node.attrib and len(node) == 0
            ]
            assert len(matches) == 1
            result_metadata.remove(matches[0])
    if task == "A11":
        matches = [
            node
            for node in result_metadata.findall(OPF + "meta")
            if node.attrib == {"property": "schema:accessMode"}
            and node.text == "textual"
            and len(node) == 0
        ]
        assert len(matches) == 1
        result_metadata.remove(matches[0])
    if task in {"A03", "A04", "A11"}:
        allowed.add(CHAPTER)
        chapter = xml(source[CHAPTER])
        if task == "A03":
            for node in chapter.iter(NS + "p"):
                if node.text == "Old title":
                    node.text = "Revised title"
        else:
            matches = [node for node in chapter.iter() if node.get("id") == "first"]
            assert len(matches) == 1
            matches[0].set("lang", "fr" if task == "A04" else "en")
        assert canonical(chapter) == canonical(xml(book[CHAPTER]))
    if task == "A05":
        css = "EPUB/styles/main.css"
        assert css_signature(source[css], source=True) == css_signature(
            book[css], source=False
        ), "unauthorized CSS change"
        allowed.add(css)
    if task == "A06":
        manifest = actual.find(OPF + "manifest")
        spine = actual.find(OPF + "spine")
        assert manifest is not None and spine is not None
        added = [node for node in manifest if node.get("href") == "text/part-two.xhtml"]
        assert len(added) == 1
        assert set(added[0].attrib) == {"id", "href", "media-type"}
        assert added[0].get("media-type") == "application/xhtml+xml"
        references = [node for node in spine if node.get("idref") == added[0].get("id")]
        assert len(references) == 1 and set(references[0].attrib) == {"idref"}
        spine.remove(references[0])
        manifest.remove(added[0])
        allowed.update({CHAPTER, SECOND, "EPUB/nav.xhtml"})
    if task == "A07":
        old_css, new_css = "EPUB/styles/main.css", "EPUB/styles/reading.css"
        assert book[new_css] == source[old_css]
        item = next(
            node
            for node in expected.findall(f"{OPF}manifest/{OPF}item")
            if node.get("href") == "styles/main.css"
        )
        item.set("href", "styles/reading.css")
        chapter = xml(source[CHAPTER])
        for node in chapter.iter(NS + "link"):
            if node.get("href") == "../styles/main.css":
                node.set("href", "../styles/reading.css")
        assert canonical(chapter) == canonical(xml(book[CHAPTER]))
        allowed.update({old_css, new_css, CHAPTER})
    if task == "A08":
        fonts = [path for path in source if path.endswith(".ttf")]
        assert len(fonts) == 1
        allowed.add(fonts[0])
        verify_font_subset(source[fonts[0]], book[fonts[0]])
    assert normalized_package(expected) == normalized_package(actual), (
        "unauthorized package change"
    )
    for resource in source.keys() | book.keys():
        if resource not in allowed:
            assert source.get(resource) == book.get(resource), (
                f"unauthorized resource change: {resource}"
            )


def check_draft_artifact(
    draft: Path, chapter: str, book: dict[str, bytes], calls: list[tuple[dict, dict]]
) -> None:
    assert (
        draft.is_file() and not draft.is_symlink() and draft.stat().st_size <= MAX_BYTES
    )
    with closing(
        sqlite3.connect(draft.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
    ) as connection:
        connection.execute("PRAGMA trusted_schema=OFF")
        revision, identifier = connection.execute(
            "SELECT revision, identifier FROM book WHERE id=1"
        ).fetchone()
        metadata = json.loads(
            connection.execute("SELECT value FROM metadata WHERE id=1").fetchone()[0]
        )
        chapters = connection.execute(
            "SELECT resource, title, data, sha256 FROM chapters "
            "JOIN resources ON resource=path ORDER BY position"
        ).fetchall()
        assert connection.execute("SELECT count(*) FROM resources").fetchone()[0] == 1
    assert metadata["title"] == CREATION_TITLES["A10"] and metadata["language"] == "en"
    assert len(chapters) == 1
    resource, title, data, checksum = chapters[0]
    assert resource == chapter and title == "Local chapter"
    assert hashlib.sha256(data).hexdigest() == checksum
    assert canonical(xml(data)) == canonical(xml(book[chapter]))
    _, opf = package(book)
    assert opf.findtext(f"{OPF}metadata/{DC}identifier") == identifier
    assert check_revision(calls, revision), (
        "draft revision differs from published draft"
    )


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
            for kind, expected in inventory_rows(book, name, opf).items():
                assert complete_pages(calls, kind, expected), f"incomplete {kind} pages"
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
    verify_authorized_changes(task, source, book)
    if task == "A06":
        assert set(book) == set(source) | {SECOND}
        assert reading_order(name, opf) == [CHAPTER, SECOND]
        assert links(book, name, opf) == [(CHAPTER, "Chapter"), (SECOND, "Part two")]
        verify_split_documents(source, book)
    elif task in {"A09", "A10"}:
        expected_title = CREATION_TITLES[task]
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
        verify_created_text(
            document, (work / "chapter.txt").read_bytes().decode("utf-8-sig")
        )
        manifest = {
            str(PurePosixPath(name).parent / item.attrib["href"])
            for item in opf.findall(f"{OPF}manifest/{OPF}item")
        }
        assert set(book) == manifest | {name, "mimetype", "META-INF/container.xml"}
        if task == "A10":
            check_draft_artifact(work / "book.epubkit", chapter, book, calls)
    elif task == "A07":
        assert set(book) == (
            set(source) - {"EPUB/styles/main.css"} | {"EPUB/styles/reading.css"}
        )
    else:
        assert set(book) == set(source), "unexpected EPUB member"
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
            sqlite3.Error,
            TypeError,
        ) as exc:
            outcome["reason"] = str(exc) or type(exc).__name__
            failed = True
        print(json.dumps(outcome, ensure_ascii=False), flush=True)
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
