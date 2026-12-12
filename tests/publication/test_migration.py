import posixpath
from collections import Counter
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote, urlsplit
from zipfile import ZipFile

import pytest

from epubkit.book.archive import path_digest
from epubkit.book.package import etree
from epubkit.models import EditRequest, MetadataReplace
from epubkit.samples import sample_root
from epubkit.transaction import execute

OPF = "{http://www.idpf.org/2007/opf}"
DC = "{http://purl.org/dc/elements/1.1/}"
XSI_TYPE = "{http://www.w3.org/2001/XMLSchema-instance}type"
GUIDE_TYPES = {
    "cover": "cover",
    "toc": "toc",
    "text": "bodymatter",
    "title-page": "titlepage",
    "copyright-page": "copyright-page",
    "index": "index",
    "glossary": "glossary",
    "bibliography": "bibliography",
    "preface": "preface",
    "acknowledgements": "acknowledgments",
    "dedication": "dedication",
    "foreword": "foreword",
}
XHTML = "{http://www.w3.org/1999/xhtml}"
NCX = "{http://www.daisy.org/z3986/2005/ncx/}"
EPUB_TYPE = "{http://www.idpf.org/2007/ops}type"
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"
SVG = "{http://www.w3.org/2000/svg}"


def parse(data: bytes):
    parser = etree.XMLParser(
        resolve_entities=False, load_dtd=False, no_network=True, recover=False
    )
    root = etree.fromstring(data, parser)
    tree = root.getroottree()
    dtd = tree.docinfo.internalDTD
    if dtd is not None and dtd.entities():
        raise ValueError("Entity declarations require explicit migration review")
    return tree


def equivalent_xhtml(before: bytes, after: bytes, title: str | None = None) -> bool:
    original, candidate = parse(before), parse(after)
    root = original.getroot()
    if root.tag != XHTML + "html" or candidate.getroot().tag != root.tag:
        return False
    language, html_language = root.get(XML_LANG), root.get("lang")
    if language is not None and html_language is None:
        root.set("lang", language)
    elif html_language is not None and language is None:
        root.set(XML_LANG, html_language)
    titles = root.findall(f"{XHTML}head/{XHTML}title")
    if (
        title is not None
        and len(titles) == 1
        and len(titles[0]) == 0
        and not (titles[0].text or "").strip()
    ):
        titles[0].text = title
    for table in root.iter(XHTML + "table"):
        summary = table.get("summary")
        if summary is None:
            continue
        description = table.get("aria-description")
        if summary.strip() and description not in {None, summary}:
            return False
        if summary.strip():
            table.set("aria-description", summary)
        del table.attrib["summary"]
    if original.docinfo.public_id or original.docinfo.system_url:
        if (
            candidate.docinfo.doctype != "<!DOCTYPE html>"
            or candidate.docinfo.public_id
            or candidate.docinfo.system_url
        ):
            return False
    elif original.docinfo.doctype != candidate.docinfo.doctype:
        return False
    return etree.tostring(
        original, method="c14n", with_comments=True
    ) == etree.tostring(candidate, method="c14n", with_comments=True)


def target(resource: str, href: str) -> tuple[str, str]:
    parts = urlsplit(href)
    assert not (parts.scheme or parts.netloc or parts.query)
    path = (
        posixpath.normpath(
            posixpath.join(posixpath.dirname(resource), unquote(parts.path))
        )
        if parts.path
        else resource
    )
    return path, unquote(parts.fragment)


def manifest(root) -> dict:
    entries = root.findall(f"{OPF}manifest/{OPF}item")
    result = {item.get("id"): item for item in entries}
    assert None not in result and len(result) == len(entries), "duplicate manifest ID"
    return result


def navigation_rows(root, resource: str, *, legacy: bool) -> list:
    rows = []
    if legacy:
        for point in root.iter(NCX + "navPoint"):
            label = point.findtext(f"{NCX}navLabel/{NCX}text")
            link = point.find(NCX + "content")
            assert link is not None
            depth = sum(1 for _ in point.iterancestors(NCX + "navPoint"))
            rows.append((depth, label, target(resource, link.get("src"))))
    else:
        toc = [
            node
            for node in root.iter(XHTML + "nav")
            if "toc" in node.get(EPUB_TYPE, "").split()
        ]
        assert len(toc) == 1
        for anchor in toc[0].iter(XHTML + "a"):
            depth = sum(1 for _ in anchor.iterancestors(XHTML + "li")) - 1
            rows.append(
                (
                    depth,
                    "".join(anchor.itertext()),
                    target(resource, anchor.get("href")),
                )
            )
    return rows


def fact(node) -> tuple:
    return (
        node.tag,
        tuple(sorted(node.attrib.items())),
        node.text or "" if len(node) == 0 else (node.text or "").strip(),
        tuple((fact(child), (child.tail or "").strip()) for child in node),
    )


def meta_fact(tag: str, attributes: dict, text: str) -> tuple:
    return tag, tuple(sorted(attributes.items())), text, ()


def modified(node) -> bool:
    return (
        node.tag == OPF + "meta"
        and node.get("property") == "dcterms:modified"
        and node.get("refines") is None
    )


def timestamp(node) -> None:
    assert len(node) == 0
    text = node.text or ""
    assert (
        datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").strftime("%Y-%m-%dT%H:%M:%SZ")
        == text
    ), "invalid modification timestamp"


def verify_epub3_metadata(before: bytes, after: bytes, title: str) -> None:
    old, new = parse(before).getroot(), parse(after).getroot()
    metadata = old.find(OPF + "metadata")
    current = new.find(OPF + "metadata")
    assert metadata is not None and current is not None
    matches = [node for node in metadata.findall(DC + "title") if node.text == title]
    assert len(matches) == 1 and len(matches[0]) == 0
    matches[0].text = title + " (edited)"
    original_dates = [node for node in metadata if modified(node)]
    dates = [node for node in current if modified(node)]
    assert len(original_dates) == len(dates) == 1
    timestamp(dates[0])
    original_dates[0].text = dates[0].text
    assert fact(old) == fact(new), "unauthorized EPUB 3 package change"


def verify_legacy_metadata(old, new) -> None:
    before = old.find(OPF + "metadata")
    after = new.find(OPF + "metadata")
    assert before is not None and after is not None
    assert before.attrib == after.attrib
    assert len(after) >= len(before)
    expected_extra: list[tuple] = []
    history_ref = None
    uid = old.get("unique-identifier")
    source_id = next(
        node.text for node in before.findall(DC + "identifier") if node.get("id") == uid
    )
    for original, actual in zip(before, list(after)[: len(before)], strict=True):
        if not isinstance(original.tag, str) or not original.tag.startswith(DC):
            if modified(original):
                timestamp(actual)
                assert original.attrib == actual.attrib and modified(actual)
            else:
                assert fact(original) == fact(actual), "changed legacy metadata"
            continue
        attrs = dict(original.attrib)
        tag, text = original.tag, original.text or ""
        typed = attrs.pop(XSI_TYPE, None)
        refinements = []
        for key in list(attrs):
            if not key.startswith(OPF):
                continue
            value = attrs.pop(key)
            local = key[len(OPF) :]
            if local in {"role", "file-as"}:
                extra = {"scheme": "marc:relators"} if local == "role" else {}
                refinements.append((local, value, extra))
            elif local == "scheme" and tag == DC + "identifier":
                if value.lower() == "isbn":
                    digits = (
                        text.removeprefix("urn:isbn:").replace("-", "").replace(" ", "")
                    )
                    refinements.append(
                        (
                            "identifier-type",
                            "02" if len(digits) == 10 else "15",
                            {"scheme": "onix:codelist5"},
                        )
                    )
                else:
                    assert value.lower() in {"uri", "url", "urn", "uuid"}
                    refinements.append(("identifier-type", value, {}))
            elif local == "event" and tag == DC + "date":
                if value == "publication":
                    pass
                elif value in {"creation", "conversion"}:
                    tag = OPF + "meta"
                    attrs["property"] = "dcterms:created"
                elif value == "modification":
                    tag = OPF + "meta"
                    attrs["property"] = "schema:dateModified"
                    ref = actual.get("refines")
                    assert isinstance(ref, str) and ref.startswith("#")
                    if history_ref is None:
                        history_ref = ref
                        expected_extra.append(
                            meta_fact(DC + "source", {"id": ref[1:]}, source_id)
                        )
                    assert ref == history_ref, "changed historical date source"
                    attrs["refines"] = ref
                else:
                    raise AssertionError("unrecognized legacy date")
            else:
                raise AssertionError("unrecognized legacy metadata attribute")
        if typed:
            prefix, _, kind = typed.partition(":")
            assert original.nsmap.get(prefix) == "http://purl.org/dc/terms/"
            if original.tag == DC + "subject" and kind == "LCC":
                refinements.extend([("authority", "LCC", {}), ("term", text, {})])
            elif original.tag == DC + "subject" and kind == "LCSH":
                properties = {"property": "dcterms:subject", "scheme": "dcterms:LCSH"}
                if XML_LANG in attrs:
                    properties[XML_LANG] = attrs[XML_LANG]
                expected_extra.append(meta_fact(OPF + "meta", properties, text))
            else:
                assert (original.tag == DC + "date" and kind == "W3CDTF") or (
                    original.tag == DC + "language" and kind in {"RFC4646", "RFC5646"}
                )
        if refinements:
            identity = attrs.get("id") or actual.get("id")
            assert identity
            attrs["id"] = identity
            for prop, value, extra in refinements:
                expected_extra.append(
                    meta_fact(
                        OPF + "meta",
                        {"property": prop, "refines": "#" + identity, **extra},
                        value,
                    )
                )
        assert fact(actual) == (
            tag,
            tuple(sorted(attrs.items())),
            text,
            fact(original)[3],
        ), "changed legacy metadata value or attributes"
    extra_nodes = list(after)[len(before) :]
    dates = [node for node in after if modified(node)]
    assert len(dates) == 1
    timestamp(dates[0])
    if not any(modified(node) for node in before):
        assert dates[0] in extra_nodes
        assert dates[0].attrib == {"property": "dcterms:modified"}
        extra_nodes.remove(dates[0])
    assert Counter(map(fact, extra_nodes)) == Counter(expected_extra), (
        "missing or extra legacy metadata refinement"
    )


def verify_auxiliary_navigation(
    old, ncx, nav, package: str, ncx_path: str, nav_path: str
) -> None:
    sections = {}
    for section in nav.iter(XHTML + "nav"):
        kind = section.get(EPUB_TYPE)
        assert kind in {"toc", "page-list", "landmarks"} and kind not in sections
        sections[kind] = section
    pages = [
        (
            point.findtext(f"{NCX}navLabel/{NCX}text"),
            target(ncx_path, point.find(NCX + "content").get("src")),
        )
        for point in ncx.iter(NCX + "pageTarget")
    ]
    guide = old.find(OPF + "guide")
    landmarks = (
        [
            (
                GUIDE_TYPES[ref.get("type")],
                ref.get("title"),
                target(package, ref.get("href")),
            )
            for ref in guide.findall(OPF + "reference")
        ]
        if guide is not None
        else []
    )
    expected = (
        {"toc"}
        | ({"page-list"} if pages else set())
        | ({"landmarks"} if landmarks else set())
    )
    assert sections.keys() == expected, "missing or extra navigation section"
    if pages:
        assert pages == [
            ("".join(anchor.itertext()), target(nav_path, anchor.get("href")))
            for anchor in sections["page-list"].iter(XHTML + "a")
        ], "changed page-list"
    if landmarks:
        assert landmarks == [
            (
                anchor.get(EPUB_TYPE),
                "".join(anchor.itertext()),
                target(nav_path, anchor.get("href")),
            )
            for anchor in sections["landmarks"].iter(XHTML + "a")
        ], "changed landmarks"


def members(path: Path) -> dict[str, bytes]:
    with ZipFile(path) as archive:
        files = [info for info in archive.infolist() if not info.is_dir()]
        entries = {info.filename: archive.read(info) for info in files}
        assert len(entries) == len(files), "duplicate publication member"
        return entries


def verify_migration(
    before: dict[str, bytes], after: dict[str, bytes], package: str
) -> None:
    old = parse(before[package]).getroot()
    new = parse(after[package]).getroot()
    assert dict(old.attrib) | {"version": "3.0"} == dict(new.attrib), (
        "changed package attributes"
    )
    verify_legacy_metadata(old, new)
    assert [
        fact(node)
        for node in old
        if node.tag not in {OPF + "metadata", OPF + "manifest"}
    ] == [
        fact(node)
        for node in new
        if node.tag not in {OPF + "metadata", OPF + "manifest"}
    ], "changed package structure"
    old_items, new_items = manifest(old), manifest(new)
    assert [key for key in new_items if key in old_items] == list(old_items), (
        "changed manifest order"
    )
    cover = old.find(f"{OPF}metadata/{OPF}meta[@name='cover']")
    cover_id = cover.get("content") if cover is not None else None
    old_spine, new_spine = old.find(OPF + "spine"), new.find(OPF + "spine")
    assert old_spine is not None and new_spine is not None
    assert [dict(node.attrib) for node in old_spine] == [
        dict(node.attrib) for node in new_spine
    ], "changed reading order"
    assert old_spine.attrib == new_spine.attrib, "changed spine attributes"
    old_files = {
        target(package, item.get("href"))[0]: item.get("media-type")
        for item in old_items.values()
    }
    for identity, item in old_items.items():
        replacement = new_items[identity]
        assert {k: v for k, v in replacement.attrib.items() if k != "properties"} == {
            k: v for k, v in item.attrib.items() if k != "properties"
        }, "changed manifest resource"
        old_props = set(item.get("properties", "").split())
        new_props = set(replacement.get("properties", "").split())
        required = old_props | ({"cover-image"} if identity == cover_id else set())
        resource = target(package, item.get("href"))[0]
        if (
            item.get("media-type") == "application/xhtml+xml"
            and next(parse(before[resource]).getroot().iter(SVG + "svg"), None)
            is not None
        ):
            required.add("svg")
        assert new_props == required, "incorrect manifest properties"
    added_ids = new_items.keys() - old_items.keys()
    assert len(added_ids) == 1
    nav = new_items[next(iter(added_ids))]
    assert nav.get("properties") == "nav"
    assert nav.get("media-type") == "application/xhtml+xml"
    nav_path = target(package, nav.get("href"))[0]
    assert nav_path not in before
    assert after.keys() == before.keys() | {nav_path}, (
        "unexpected missing or added publication member"
    )
    ncx_path = target(package, old_items[old_spine.get("toc")].get("href"))[0]
    ncx_root = parse(before[ncx_path]).getroot()
    nav_root = parse(after[nav_path]).getroot()
    old_navigation = navigation_rows(ncx_root, ncx_path, legacy=True)
    assert old_navigation == navigation_rows(nav_root, nav_path, legacy=False), (
        "changed navigation"
    )
    verify_auxiliary_navigation(
        old,
        ncx_root,
        nav_root,
        package,
        ncx_path,
        nav_path,
    )
    titles: dict[str, set[str]] = {}
    for _, label, (resource, fragment) in old_navigation:
        if not fragment:
            titles.setdefault(resource, set()).add(label)
    for resource, data in before.items():
        if resource == package or data == after[resource]:
            continue
        assert old_files.get(resource) == "application/xhtml+xml", (
            f"unexpected changed resource: {resource}"
        )
        labels = titles.get(resource, set())
        title = next(iter(labels)) if len(labels) == 1 else None
        assert equivalent_xhtml(data, after[resource], title), (
            f"unexpected XHTML change: {resource}"
        )


LEGACY = (
    b'<?xml version="1.0"?>'
    b'<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.1//EN" '
    b'"http://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd">'
    b'<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="en">'
    b'<head><title>Title</title></head><body><p id="one">Text</p>'
    b'<table summary="Description"><tr><td>Cell</td></tr></table></body></html>'
)
MODERN = (
    b'<?xml version="1.0"?>'
    b"<!DOCTYPE html>"
    b'<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="en" lang="en">'
    b'<head><title>Title</title></head><body><p id="one">Text</p>'
    b'<table aria-description="Description"><tr><td>Cell</td></tr></table>'
    b"</body></html>"
)


def test_allowed_legacy_normalization() -> None:
    assert equivalent_xhtml(LEGACY, MODERN)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (b"Text", b"Changed"),
        (b'id="one"', b'id="two"'),
        (b"Description", b"Other"),
        (b'lang="en"', b'lang="fr"'),
        (b"<p", b"<p class='new'"),
    ],
)
def test_reject_unauthorized_changes(old: bytes, new: bytes) -> None:
    assert not equivalent_xhtml(LEGACY, MODERN.replace(old, new))


def test_title_may_only_copy_registered_authored_label() -> None:
    empty = LEGACY.replace(b"<title>Title</title>", b"<title></title>")
    assert equivalent_xhtml(empty, MODERN, title="Title")
    assert not equivalent_xhtml(empty, MODERN)
    assert not equivalent_xhtml(empty, MODERN, title="Different")


@pytest.mark.epubcheck
def test_kb_migration_preserves_publication(tmp_path: Path) -> None:
    source = sample_root() / "epub2/kb-text-image.epub"
    output = tmp_path / "result.epub"
    execute(
        EditRequest(
            source=str(source),
            output=str(output),
            source_sha256=path_digest(source),
            operations=[],
        )
    )
    package = "OEBPS/content.opf"
    nav = "OEBPS/epubkit-nav.xhtml"
    original, candidate = members(source), members(output)

    def check(entries: dict[str, bytes]) -> None:
        verify_migration(original, entries, package)

    check(candidate)
    with pytest.raises(AssertionError, match="unexpected missing or added"):
        check({**candidate, "unregistered.txt": b"extra"})
    for name, xpath in (
        (package, "//*[local-name()='meta'][@property='schema:dateModified']"),
        (package, "//*[local-name()='creator']"),
        (nav, "//*[local-name()='nav'][@*[local-name()='type']='landmarks']"),
    ):
        root = etree.fromstring(candidate[name])
        nodes = root.xpath(xpath)
        assert len(nodes) == 1
        nodes[0].getparent().remove(nodes[0])
        with pytest.raises(AssertionError):
            check({**candidate, name: etree.tostring(root)})
    root = etree.fromstring(candidate[package])
    manifest = root.find(".//{*}manifest")
    item = manifest[0]
    manifest.append(etree.fromstring(etree.tostring(item)))
    with pytest.raises(AssertionError, match="duplicate manifest ID"):
        check({**candidate, package: etree.tostring(root)})
    for property_name in ("svg", "cover-image"):
        root = etree.fromstring(candidate[package])
        node = root.xpath(f"//*[local-name()='item'][@properties='{property_name}']")[0]
        del node.attrib["properties"]
        with pytest.raises(AssertionError, match="incorrect manifest properties"):
            check({**candidate, package: etree.tostring(root)})


@pytest.mark.epubcheck
def test_epub3_package_changes_only_title_and_timestamp(tmp_path: Path) -> None:
    source = sample_root() / "epub3/ocf-zip-valid.epub"
    with ZipFile(source) as archive:
        container = archive.read("META-INF/container.xml")
        name = etree.fromstring(container).find(".//{*}rootfile").get("full-path")
        before = archive.read(name)
    title = "Minimal EPUB 3.0"
    output = tmp_path / "edited.epub"
    execute(
        EditRequest(
            source=str(source),
            output=str(output),
            source_sha256=path_digest(source),
            operations=[
                MetadataReplace(
                    field="title", expected=title, value=title + " (edited)"
                )
            ],
        )
    )
    with ZipFile(output) as archive:
        after = archive.read(name)
    verify_epub3_metadata(before, after, title)
    with pytest.raises(AssertionError, match="unauthorized EPUB 3 package change"):
        verify_epub3_metadata(before, after.replace(b">en</", b">fr</"), title)
