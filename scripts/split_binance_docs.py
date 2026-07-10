"""Split a Binance Developer Docs Markdown snapshot into categorized files.

The input is the official `llms-full.txt` snapshot saved as Markdown by this
project. Each `## Document:` block becomes one Markdown file. The official
page URL determines the directory hierarchy, so this works independently of
page titles and keeps products separated, for example:

    products/spot/rest-api.md
    products/derivatives-trading-usds-futures/general-info.md
    sdks-tools/connectors/python.md
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from pathlib import Path, PurePosixPath
from typing import Iterable
from urllib.parse import urljoin, urlsplit


OFFICIAL_SITE = "https://developers.binance.com"
DOCUMENT_MARKER = re.compile(r"^## Document: (?P<title>.+)$", re.MULTILINE)
URL_LINE = re.compile(r"^URL:\s*(?P<url>\S+)\s*$", re.MULTILINE)
FRONTMATTER = re.compile(r"\A---\r?\n(?P<metadata>.*?)\r?\n---\r?\n", re.DOTALL)
INVALID_WINDOWS_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


@dataclass(frozen=True)
class Document:
    """One documentation block extracted from the aggregated official file."""

    number: int
    title: str
    official_url: str
    body: str
    output_path: PurePosixPath


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Split an official Binance Markdown snapshot into categorized "
            "per-page Markdown files."
        )
    )
    parser.add_argument(
        "source",
        type=Path,
        help="Path to binance-developer-docs-full_YYYY-MM-DD.md.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help=(
            "Destination directory. Defaults to a sibling directory named "
            "split_YYYY-MM-DD, using the date in the source filename."
        ),
    )
    return parser.parse_args()


def source_snapshot_date(source: Path, text: str) -> str:
    """Read the snapshot date from frontmatter, then fall back to its name."""

    match = FRONTMATTER.match(text)
    if match:
        date_match = re.search(
            r"^retrieved_on:\s*(?P<date>.+)$",
            match.group("metadata"),
            re.MULTILINE,
        )
        if date_match:
            return date_match.group("date").strip()

    name_match = re.search(r"_(\d{4}-\d{2}-\d{2})\.md$", source.name)
    if name_match:
        return name_match.group(1)
    return "unknown"


def default_output_directory(source: Path) -> Path:
    match = re.search(r"_(\d{4}-\d{2}-\d{2})\.md$", source.name)
    suffix = match.group(1) if match else date.today().isoformat()
    return source.parent / f"split_{suffix}"


def safe_segment(segment: str) -> str:
    """Convert one URL path segment to a safe, non-empty Windows file name."""

    sanitized = INVALID_WINDOWS_NAME.sub("_", segment).strip(" .")
    if not sanitized or sanitized in {".", ".."}:
        return "unnamed"
    return sanitized


def output_path_for_url(url: str) -> PurePosixPath:
    """Map /en/docs/products/spot/rest-api to products/spot/rest-api.md."""

    url_path = urlsplit(url).path
    segments = [segment for segment in url_path.split("/") if segment]
    if segments[:2] == ["en", "docs"]:
        segments = segments[2:]
    if not segments:
        segments = ["uncategorized"]

    safe_segments = [safe_segment(segment) for segment in segments]
    return PurePosixPath(*safe_segments[:-1], f"{safe_segments[-1]}.md")


def unique_output_path(
    proposed: PurePosixPath, used_casefolded_paths: set[str]
) -> PurePosixPath:
    """Avoid collisions on Windows' case-insensitive filesystem."""

    if proposed.as_posix().casefold() not in used_casefolded_paths:
        used_casefolded_paths.add(proposed.as_posix().casefold())
        return proposed

    stem = proposed.stem
    for counter in range(2, 10_000):
        candidate = proposed.with_name(f"{stem}-{counter}{proposed.suffix}")
        if candidate.as_posix().casefold() not in used_casefolded_paths:
            used_casefolded_paths.add(candidate.as_posix().casefold())
            return candidate
    raise RuntimeError(f"Could not allocate a unique filename for {proposed}")


def parse_documents(text: str) -> list[Document]:
    """Extract all complete `## Document:` blocks from the source text."""

    markers = list(DOCUMENT_MARKER.finditer(text))
    if not markers:
        raise ValueError("No `## Document:` blocks were found in the source file.")

    documents: list[Document] = []
    used_paths: set[str] = set()
    for index, marker in enumerate(markers):
        block_end = markers[index + 1].start() if index + 1 < len(markers) else len(text)
        block = text[marker.start() : block_end].rstrip() + "\n"
        url_match = URL_LINE.search(block)
        if not url_match:
            raise ValueError(
                f"Document block {index + 1} ({marker.group('title')!r}) has no URL line."
            )

        relative_path = unique_output_path(
            output_path_for_url(url_match.group("url")),
            used_paths,
        )
        documents.append(
            Document(
                number=index + 1,
                title=marker.group("title").strip(),
                official_url=urljoin(OFFICIAL_SITE, url_match.group("url")),
                body=block,
                output_path=relative_path,
            )
        )
    return documents


def yaml_string(value: str) -> str:
    """JSON strings are valid YAML double-quoted scalars."""

    return json.dumps(value, ensure_ascii=False)


def write_document(document: Document, output_root: Path, snapshot_date: str) -> None:
    """Write one small Markdown file with provenance metadata."""

    target = output_root.joinpath(*document.output_path.parts)
    target.parent.mkdir(parents=True, exist_ok=True)
    metadata = (
        "---\n"
        f"title: {yaml_string(document.title)}\n"
        f"official_url: {yaml_string(document.official_url)}\n"
        f"snapshot_date: {yaml_string(snapshot_date)}\n"
        f"document_number: {document.number}\n"
        "---\n\n"
    )
    target.write_text(metadata + document.body, encoding="utf-8", newline="\n")


def parent_directories(path: PurePosixPath) -> Iterable[PurePosixPath]:
    """Yield the root and every parent directory of one output document."""

    parent = path.parent
    yield PurePosixPath(".")
    while parent != PurePosixPath("."):
        yield parent
        parent = parent.parent


def relative_link(from_directory: PurePosixPath, to_path: PurePosixPath) -> str:
    """Return a Markdown-relative POSIX link without third-party packages."""

    source_parts = () if from_directory == PurePosixPath(".") else from_directory.parts
    target_parts = to_path.parts
    shared = 0
    for left, right in zip(source_parts, target_parts):
        if left != right:
            break
        shared += 1
    return "/".join(("..",) * (len(source_parts) - shared) + target_parts[shared:])


def write_directory_indexes(
    documents: list[Document],
    output_root: Path,
    source: Path,
    snapshot_date: str,
    source_sha256: str,
) -> None:
    """Create navigable README.md indexes at the root and every category."""

    documents_by_directory: dict[PurePosixPath, list[Document]] = defaultdict(list)
    all_directories: set[PurePosixPath] = {PurePosixPath(".")}
    for document in documents:
        documents_by_directory[document.output_path.parent].append(document)
        all_directories.update(parent_directories(document.output_path))

    child_directories: dict[PurePosixPath, set[PurePosixPath]] = defaultdict(set)
    for directory in all_directories:
        if directory != PurePosixPath("."):
            child_directories[directory.parent].add(directory)

    def descendant_document_count(directory: PurePosixPath) -> int:
        if directory == PurePosixPath("."):
            return len(documents)
        return sum(
            1
            for document in documents
            if document.output_path.is_relative_to(directory)
        )

    for directory in sorted(all_directories, key=lambda item: item.as_posix().casefold()):
        display_name = "Binance Developer Docs — split index"
        if directory != PurePosixPath("."):
            display_name = f"Binance Developer Docs — {directory.as_posix()}"

        lines = [
            f"# {display_name}",
            "",
            f"- **Snapshot date:** {snapshot_date}",
            f"- **Source snapshot:** `{source.name}`",
            f"- **Source content SHA-256:** `{source_sha256}`",
            f"- **Documents under this directory:** {descendant_document_count(directory)}",
            "",
        ]

        children = sorted(
            child_directories[directory],
            key=lambda item: item.name.casefold(),
        )
        if children:
            lines.extend(["## Categories", ""])
            for child in children:
                child_readme = child / "README.md"
                link = relative_link(directory, child_readme)
                lines.append(
                    f"- [{child.name}]({link}) — "
                    f"{descendant_document_count(child)} document(s)"
                )
            lines.append("")

        direct_documents = sorted(
            documents_by_directory[directory],
            key=lambda item: item.output_path.name.casefold(),
        )
        if direct_documents:
            lines.extend(["## Documents", ""])
            for document in direct_documents:
                link = relative_link(directory, document.output_path)
                lines.append(f"- [{document.title}]({link})")
            lines.append("")

        target_directory = output_root.joinpath(*directory.parts)
        target_directory.mkdir(parents=True, exist_ok=True)
        (target_directory / "README.md").write_text(
            "\n".join(lines),
            encoding="utf-8",
            newline="\n",
        )


def write_manifest(
    documents: list[Document],
    output_root: Path,
    source: Path,
    snapshot_date: str,
    source_sha256: str,
) -> None:
    """Write a machine-readable file map for search tools and automation."""

    top_level = defaultdict(int)
    for document in documents:
        category = (
            document.output_path.parts[0]
            if len(document.output_path.parts) > 1
            else "_root"
        )
        top_level[category] += 1

    manifest = {
        "schema_version": 1,
        "official_site": OFFICIAL_SITE,
        "source_snapshot": source.name,
        "snapshot_date": snapshot_date,
        "source_content_sha256": source_sha256,
        "document_count": len(documents),
        "top_level_categories": dict(sorted(top_level.items())),
        "documents": [
            {
                "number": document.number,
                "title": document.title,
                "official_url": document.official_url,
                "file": document.output_path.as_posix(),
            }
            for document in documents
        ],
    }
    (output_root / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def main() -> int:
    args = parse_args()
    source = args.source.resolve()
    if not source.is_file():
        print(f"Source file does not exist: {source}", file=sys.stderr)
        return 2

    output_root = (args.output or default_output_directory(source)).resolve()
    if output_root.exists():
        print(
            f"Refusing to overwrite existing output directory: {output_root}\n"
            "Choose a new --output directory or remove the old split explicitly.",
            file=sys.stderr,
        )
        return 2

    text = source.read_text(encoding="utf-8")
    snapshot_date = source_snapshot_date(source, text)
    source_sha256 = hashlib.sha256(text.encode("utf-8")).hexdigest()
    documents = parse_documents(text)

    output_root.mkdir(parents=True)
    try:
        for document in documents:
            write_document(document, output_root, snapshot_date)
        write_directory_indexes(
            documents,
            output_root,
            source,
            snapshot_date,
            source_sha256,
        )
        write_manifest(
            documents,
            output_root,
            source,
            snapshot_date,
            source_sha256,
        )
    except Exception:
        # Do not hide partially written output, so it can be inspected or
        # manually removed. The command never deletes existing directories.
        print(f"Split failed; partial output is at: {output_root}", file=sys.stderr)
        raise

    print(f"Created {len(documents)} Markdown documents in: {output_root}")
    print(f"Root index: {output_root / 'README.md'}")
    print(f"Manifest: {output_root / 'manifest.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
