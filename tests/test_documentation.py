import re
from pathlib import Path

from epubkit.book import archive
from epubkit.engine import tool_specs
from epubkit.tools.resources import references


def agent_documents(root: Path) -> tuple[Path, ...]:
    return (
        root / "AGENTS.md",
        root / "SKILL.md",
        root / "README.md",
        root / "tests" / "README.md",
        root / "CHANGELOG.md",
        *sorted((root / "references").glob("*.md")),
        root / "src" / "epubkit" / "samples" / "README.md",
    )


def markdown_links(source: str) -> list[str]:
    return re.findall(r"\]\(([^)]+)\)", source)


def heading_anchors(source: str) -> set[str]:
    anchors: set[str] = set()
    for heading in re.findall(r"^#{1,6} +(.+)$", source, re.MULTILINE):
        slug = re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-")
        anchor = slug
        index = 1
        while anchor in anchors:
            anchor = f"{slug}-{index}"
            index += 1
        anchors.add(anchor)
    return anchors


def missing_links(path: Path, source: str) -> list[str]:
    missing = []
    for link in markdown_links(source):
        if "://" in link:
            continue
        name, _, anchor = link.partition("#")
        target = path.parent / name if name else path
        if name and not target.exists():
            missing.append(link)
        elif anchor and target.suffix == ".md":
            content = source if target == path else target.read_text(encoding="utf-8")
            if anchor not in heading_anchors(content):
                missing.append(link)
    return missing


def test_agent_reference_links_exist() -> None:
    root = Path(__file__).resolve().parents[1]
    for path in agent_documents(root):
        assert not (missing := missing_links(path, path.read_text(encoding="utf-8"))), (
            f"{path.relative_to(root)}: missing local links {missing}"
        )


def test_missing_link_probe(tmp_path: Path) -> None:
    guide = tmp_path / "guide.md"
    (tmp_path / "valid.md").write_text("# Heading\n", encoding="utf-8")
    assert missing_links(
        guide,
        "# Local\n[valid](valid.md#heading) [local](#local) "
        "[missing](missing.md) [anchor](valid.md#typo) [bad](#typo) "
        "[remote](https://example.org)",
    ) == ["missing.md", "valid.md#typo", "#typo"]


def documented_operations(source: str, categories: set[str]) -> set[str]:
    names = {
        name
        for name in re.findall(r"`([a-z][a-z_]*\.[a-z][a-z_]*)`", source)
        if name.partition(".")[0] in categories
    }
    names.update(
        re.findall(
            r"""--operation(?:\s+|=)["']?([a-zA-Z][\w-]*(?:\.[\w-]+)+)""",
            source,
        )
    )
    return names


def discovery_strings(specs: dict[str, object], key: str) -> set[str]:
    values = specs[key]
    assert isinstance(values, list)
    assert all(isinstance(value, str) for value in values)
    return set(values)


def unknown_documented_operations(source: str, specs: dict[str, object]) -> set[str]:
    categories = discovery_strings(specs, "categories")
    operations = set().union(
        *(
            discovery_strings(specs, name)
            for name in (
                "operations",
                "query_operations",
                "publication_operations",
                "transaction_operations",
                "draft_operations",
                "draft_edit_operations",
            )
        )
    )
    operations.update(
        f"query.{kind}" for kind in discovery_strings(specs, "query_kinds")
    )
    return documented_operations(source, categories) - operations


def test_documented_operations_exist() -> None:
    root = Path(__file__).resolve().parents[1]
    specs = tool_specs(False)
    for path in agent_documents(root):
        unknown = unknown_documented_operations(path.read_text(encoding="utf-8"), specs)
        assert not unknown, (
            f"{path.name}: discover current operation names: {sorted(unknown)}"
        )


def test_documented_operation_probe() -> None:
    assert unknown_documented_operations(
        "`query.spine` `query.typo` --operation draft.typo "
        "--operation unknown.typo --operation='query.spine.extra' "
        '--operation="query.spine" `error.code` `chapter.filename`',
        tool_specs(False),
    ) == {
        "query.typo",
        "draft.typo",
        "unknown.typo",
        "query.spine.extra",
        "chapter.filename",
    }


def test_all_domain_guides_are_indexed() -> None:
    root = Path(__file__).resolve().parents[1]
    reference = root / "references" / "tools.md"
    source = reference.read_text(encoding="utf-8")
    guide_section = source.partition("## Guides\n")[2].partition("\n## ")[0]
    links = markdown_links(guide_section)
    expected = {path.name for path in reference.parent.glob("*.md")} - {reference.name}
    assert set(links) == expected and len(links) == len(expected), (
        "Index every domain guide exactly once"
    )


def test_documented_resource_limits_match_code() -> None:
    root = Path(__file__).resolve().parents[1]
    source = (root / "references" / "transactions.md").read_text(encoding="utf-8")
    limits = (
        f"Request/XML {archive.MAX_XML_BYTES // 1024**2} MiB; "
        f"archive {archive.MAX_ENTRIES:,} entries and "
        f"{archive.MAX_TOTAL_BYTES // 1024**3} GiB expanded; "
        f"staged {archive.MAX_STAGED_BYTES // 1024**2} MiB; "
        f"reference scan {references.MAX_SCAN_BYTES // 1024**2} MiB and "
        f"{references.MAX_REFERENCES:,} references."
    )
    assert limits in source, "Update operational resource limits from code"
