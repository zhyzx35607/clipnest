"""Render clips as a standard Netscape bookmark HTML document."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from html import escape
from urllib.parse import urlsplit


def export_bookmarks_json(
    collection_name: str, clips: list[dict[str, object]]
) -> tuple[str, int]:
    """Return a folder-grouped JSON bookmark document and omitted URL count."""
    return export_bookmark_folders_json([(collection_name, clips)])


def export_bookmark_folders_json(
    folders: list[tuple[str, list[dict[str, object]]]],
) -> tuple[str, int]:
    """Return generic JSON bookmarks grouped into named folders."""
    omitted_count = 0
    rendered_folders: list[dict[str, object]] = []
    for folder_name, clips in folders:
        bookmarks: list[dict[str, object]] = []
        for clip in clips:
            url = clip.get("url")
            if not isinstance(url, str) or not _is_http_url(url):
                omitted_count += 1
                continue
            title = clip.get("title", "")
            title_text = title if isinstance(title, str) else str(title or "")
            tags = clip.get("tags", [])
            tag_values = (
                [tag for tag in tags if isinstance(tag, str)]
                if isinstance(tags, (list, tuple))
                else []
            )
            notes = clip.get("notes", "")
            notes_text = notes if isinstance(notes, str) else str(notes or "")
            bookmarks.append(
                {
                    "title": title_text,
                    "url": url,
                    "tags": tag_values,
                    "notes": notes_text,
                }
            )

        if bookmarks:
            rendered_folders.append(
                {"name": folder_name, "bookmarks": bookmarks}
            )

    document = {"folders": rendered_folders}
    return json.dumps(document, ensure_ascii=False, indent=2) + "\n", omitted_count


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
    folder_tree: dict[str, dict[str, object]] = {}
    for folder_name, clips in folders:
        folder_bookmarks: list[str] = []
        for clip in clips:
            url = clip.get("url")
            if not isinstance(url, str) or not _is_http_url(url):
                omitted_count += 1
                continue
            title = clip.get("title", "")
            title_text = title if isinstance(title, str) else str(title or "")
            add_date = _bookmark_add_date(clip.get("created_at"))
            add_date_attribute = (
                f' ADD_DATE="{add_date}"' if add_date is not None else ""
            )
            folder_bookmarks.append(
                f'<DT><A HREF="{escape(url, quote=True)}"{add_date_attribute}>'
                f"{escape(title_text)}</A>"
            )

        if not folder_bookmarks:
            continue
        current_level = folder_tree
        for part in folder_name.split(" / "):
            node = current_level.setdefault(
                part, {"bookmarks": [], "folders": {}}
            )
            current_level = node["folders"]
        node["bookmarks"].extend(folder_bookmarks)

    def render_folder(name: str, node: dict[str, object], depth: int) -> list[str]:
        indentation = "  " * depth
        lines = [
            f"{indentation}<DT><H3>{escape(name)}</H3>",
            f"{indentation}<DL><p>",
        ]
        bookmark_indentation = f"{indentation}  "
        lines.extend(
            f"{bookmark_indentation}{bookmark}"
            for bookmark in node["bookmarks"]
        )
        for child_name, child_node in node["folders"].items():
            lines.extend(render_folder(child_name, child_node, depth + 1))
        lines.append(f"{indentation}</DL><p>")
        return lines

    rendered_folders = [
        "\n".join(render_folder(name, node, 1))
        for name, node in folder_tree.items()
    ]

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


def _bookmark_add_date(value: object) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        created_at = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=UTC)
        return str(int(created_at.timestamp()))
    except (OverflowError, OSError, ValueError):
        return None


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
