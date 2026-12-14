"""Render clips as a standard Netscape bookmark HTML document."""

from __future__ import annotations

from html import escape
from urllib.parse import urlsplit


def export_bookmarks_html(
    collection_name: str, clips: list[dict[str, object]]
) -> tuple[str, int]:
    """Return Netscape bookmark HTML and the number of omitted invalid URLs."""
    return export_bookmark_folders([(collection_name, clips)])


def export_bookmark_folders(
    folders: list[tuple[str, list[dict[str, object]]]],
) -> tuple[str, int]:
    """Return Netscape bookmark HTML grouped into named folders."""
    omitted_count = 0

    rendered_folders: list[str] = []
    for folder_name, clips in folders:
        folder_bookmarks: list[str] = []
        for clip in clips:
            url = clip.get("url")
            if not isinstance(url, str) or not _is_http_url(url):
                omitted_count += 1
                continue
            title = clip.get("title", "")
            title_text = title if isinstance(title, str) else str(title or "")
            folder_bookmarks.append(
                f'<DT><A HREF="{escape(url, quote=True)}">{escape(title_text)}</A>'
            )

        if not folder_bookmarks:
            continue
        entries = "\n".join(f"    {bookmark}" for bookmark in folder_bookmarks)
        if entries:
            entries += "\n"
        rendered_folders.append(
            "  <DT><H3>"
            f"{escape(folder_name)}"
            "</H3>\n"
            "  <DL><p>\n"
            f"{entries}"
            "  </DL><p>"
        )

    html = (
        "<!DOCTYPE NETSCAPE-Bookmark-file-1>\n"
        '<META HTTP-EQUIV="Content-Type" CONTENT="text/html; charset=UTF-8">\n'
        "<TITLE>Bookmarks</TITLE>\n"
        "<H1>Bookmarks</H1>\n"
        "<DL><p>\n"
        f"{chr(10).join(rendered_folders)}\n"
        "</DL><p>\n"
    )
    return html, omitted_count


def _is_http_url(url: str) -> bool:
    if not url or any(
        character.isspace()
        or ord(character) < 0x20
        or ord(character) == 0x7F
        for character in url
    ):
        return False
    try:
        parsed = urlsplit(url)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError:
        return False
    return (
        parsed.scheme.casefold() in {"http", "https"}
        and bool(hostname)
        and (port is None or 0 <= port <= 65535)
        and parsed.username is None
        and parsed.password is None
    )
