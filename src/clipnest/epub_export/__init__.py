"""Create EPUB 3 books from ClipNest clips using only the standard library."""

from __future__ import annotations

import html
import io
import re
import uuid
import zipfile
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from urllib.parse import urlsplit


def build_epub(
    title: str,
    clips: Iterable[Mapping[str, object]],
    description: str = "",
) -> bytes:
    """Return an EPUB 3 archive containing one readable chapter per clip.

    Clip dictionaries use the fields returned by ``CollectionStore``. ``notes``
    is shown as a short summary when present, followed by the saved body and a
    link back to the original HTTP(S) page.
    """
    normalized_title = _text(title).strip() or "ClipNest 剪藏"
    normalized_description = _text(description).strip()
    chapters = list(clips)
    if not chapters:
        raise ValueError("没有可导出的剪藏")

    book_id = f"urn:uuid:{uuid.uuid4()}"
    modified = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    chapter_files: list[str] = []
    chapter_titles: list[str] = []
    chapter_docs: list[str] = []

    for index, clip in enumerate(chapters, start=1):
        chapter_id = _chapter_id(clip, index)
        filename = f"text/{chapter_id}.xhtml"
        chapter_title = _text(clip.get("title")).strip() or f"剪藏 {index}"
        chapter_files.append(filename)
        chapter_titles.append(chapter_title)
        chapter_docs.append(
            _chapter_xhtml(
                chapter_title,
                _text(clip.get("notes")).strip(),
                _text(clip.get("content")).strip(),
                _text(clip.get("url")).strip(),
            )
        )

    nav_items = "".join(
        f'<li><a href="{html.escape(filename, quote=True)}">'
        f"{html.escape(chapter_title)}</a></li>"
        for filename, chapter_title in zip(chapter_files, chapter_titles)
    )
    nav_xhtml = _document(
        "目录",
        '<nav epub:type="toc" id="toc" aria-label="目录">'
        f"<h1>目录</h1><ol>{nav_items}</ol></nav>",
    )

    manifest = [
        '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" '
        'properties="nav" />'
    ]
    spine = []
    for index, filename in enumerate(chapter_files, start=1):
        item_id = f"chapter-{index}"
        manifest.append(
            f'<item id="{item_id}" href="{html.escape(filename, quote=True)}" '
            'media-type="application/xhtml+xml" />'
        )
        spine.append(f'<itemref idref="{item_id}" />')

    opf = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<package xmlns="http://www.idpf.org/2007/opf" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:dcterms="http://purl.org/dc/terms/" '
        'version="3.0" unique-identifier="book-id">'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f'<dc:identifier id="book-id">{html.escape(book_id)}</dc:identifier>'
        f"<dc:title>{html.escape(normalized_title)}</dc:title>"
        '<dc:language>zh-CN</dc:language>'
        f'<dc:description>{html.escape(normalized_description)}</dc:description>'
        f'<meta property="dcterms:modified">{modified}</meta>'
        "</metadata>"
        f"<manifest>{''.join(manifest)}</manifest>"
        f"<spine>{''.join(spine)}</spine>"
        "</package>"
    )

    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as epub:
        epub.writestr(
            "mimetype",
            "application/epub+zip",
            compress_type=zipfile.ZIP_STORED,
        )
        epub.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<container version="1.0" '
            'xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="OEBPS/content.opf" '
            'media-type="application/oebps-package+xml" /></rootfiles></container>',
        )
        epub.writestr("OEBPS/content.opf", opf)
        epub.writestr("OEBPS/nav.xhtml", nav_xhtml)
        for filename, document in zip(chapter_files, chapter_docs):
            epub.writestr(f"OEBPS/{filename}", document)
    return archive.getvalue()


def _chapter_xhtml(title: str, summary: str, body: str, url: str) -> str:
    sections = [f"<h1>{html.escape(title)}</h1>"]
    if summary:
        sections.append(f'<section class="summary"><h2>摘要</h2>{_render_text(summary)}</section>')
    if body:
        sections.append(f'<section class="body"><h2>正文</h2>{_render_text(body)}</section>')
    else:
        sections.append('<section class="body"><h2>正文</h2><p>暂无正文内容</p></section>')
    if _is_http_url(url):
        escaped_url = html.escape(url, quote=True)
        sections.append(
            '<p class="source">原文：'
            f'<a href="{escaped_url}">{html.escape(url)}</a></p>'
        )
    elif url:
        sections.append(f'<p class="source">原文：{html.escape(url)}</p>')
    return _document(title, "".join(sections))


def _render_text(value: str) -> str:
    paragraphs = re.split(r"\n[ \t]*\n", value.replace("\r\n", "\n").replace("\r", "\n"))
    return "".join(
        "<p>" + "<br />".join(html.escape(line) for line in paragraph.split("\n")) + "</p>"
        for paragraph in paragraphs
        if paragraph.strip()
    )


def _document(title: str, content: str) -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<html xmlns="http://www.w3.org/1999/xhtml" '
        'xmlns:epub="http://www.idpf.org/2007/ops" lang="zh-CN" xml:lang="zh-CN">'
        "<head><title>"
        + html.escape(title)
        + "</title><meta charset=\"utf-8\" /></head><body>"
        + content
        + "</body></html>"
    )


def _chapter_id(clip: Mapping[str, object], index: int) -> str:
    raw_id = str(clip.get("id", index))
    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "-", raw_id).strip("-")
    return f"chapter-{safe_id or index}"


def _is_http_url(value: str) -> bool:
    try:
        parsed = urlsplit(value)
    except ValueError:
        return False
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _text(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", "", value)


__all__ = ["build_epub"]
