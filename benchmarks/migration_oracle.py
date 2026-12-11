import posixpath
from urllib.parse import unquote, urlsplit
from zipfile import ZipFile

from benchmarks.acceptance_guard import require_assertions
from epubkit.book.package import etree

require_assertions()

OPF = "{http://www.idpf.org/2007/opf}"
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
    path = posixpath.normpath(
        posixpath.join(posixpath.dirname(resource), unquote(parts.path))
    )
    return path, unquote(parts.fragment)


def manifest(root) -> dict:
    return {item.get("id"): item for item in root.findall(f"{OPF}manifest/{OPF}item")}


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


def verify_migration(source, output, package: str, differences: set[str]) -> None:
    with ZipFile(source) as before, ZipFile(output) as after:
        old = parse(before.read(package)).getroot()
        new = parse(after.read(package)).getroot()
        old_items, new_items = manifest(old), manifest(new)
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
            assert all(
                replacement.get(key) == value
                for key, value in item.attrib.items()
                if key != "properties"
            ), "changed manifest resource"
            old_props = set(item.get("properties", "").split())
            new_props = set(replacement.get("properties", "").split())
            allowed = old_props | {"cover-image"}
            resource = target(package, item.get("href"))[0]
            if (
                item.get("media-type") == "application/xhtml+xml"
                and next(parse(before.read(resource)).getroot().iter(SVG + "svg"), None)
                is not None
            ):
                allowed.add("svg")
            assert old_props <= new_props <= allowed
        added_ids = new_items.keys() - old_items.keys()
        assert len(added_ids) == 1
        nav = new_items[next(iter(added_ids))]
        assert nav.get("properties") == "nav"
        assert nav.get("media-type") == "application/xhtml+xml"
        nav_path = target(package, nav.get("href"))[0]
        assert nav_path not in before.namelist()
        ncx_path = target(package, old_items[old_spine.get("toc")].get("href"))[0]
        old_navigation = navigation_rows(
            parse(before.read(ncx_path)).getroot(), ncx_path, legacy=True
        )
        assert old_navigation == navigation_rows(
            parse(after.read(nav_path)).getroot(), nav_path, legacy=False
        ), "changed navigation"
        titles: dict[str, set[str]] = {}
        for _, label, (resource, fragment) in old_navigation:
            if not fragment:
                titles.setdefault(resource, set()).add(label)
        for resource in differences - {package, nav_path}:
            assert old_files.get(resource) == "application/xhtml+xml", (
                f"unexpected changed resource: {resource}"
            )
            labels = titles.get(resource, set())
            title = next(iter(labels)) if len(labels) == 1 else None
            assert equivalent_xhtml(
                before.read(resource), after.read(resource), title
            ), f"unexpected XHTML change: {resource}"
