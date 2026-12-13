"""Parse Netscape-format HTML bookmarks into importable records."""

from __future__ import annotations

from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import urlsplit


@dataclass(frozen=True)
class BookmarkRecord:
    title: str
    url: str
    folder_path: tuple[str, ...]


@dataclass
class _Link:
    href: str | None
    title_attribute: str
    folder_path: tuple[str, ...]
    title_parts: list[str] = field(default_factory=list)


class _NetscapeBookmarkParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.records: list[BookmarkRecord] = []
        self._folders: list[str] = []
        self._folder_lists: list[bool] = []
        self._pending_folder: str | None = None
        self._inside_heading = False
        self._heading_parts: list[str] = []
        self._link: _Link | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.casefold()
        values = dict(attrs)
        if tag == "h3":
            self._inside_heading = True
            self._heading_parts = []
            self._pending_folder = None
        elif tag == "dl":
            has_folder = self._pending_folder is not None
            self._folder_lists.append(has_folder)
            if has_folder:
                self._folders.append(self._pending_folder or "")
            self._pending_folder = None
        elif tag == "a":
            self._finish_link()
            self._link = _Link(
                href=values.get("href"),
                title_attribute=values.get("title") or "",
                folder_path=tuple(self._folders),
            )

    def handle_endtag(self, tag: str) -> None:
        tag = tag.casefold()
        if tag == "h3" and self._inside_heading:
            self._inside_heading = False
            folder_name = self._clean_text(self._heading_parts)
            self._pending_folder = folder_name or None
        elif tag == "dl" and self._folder_lists:
            if self._folder_lists.pop() and self._folders:
                self._folders.pop()
        elif tag == "a":
            self._finish_link()

    def handle_data(self, data: str) -> None:
        if self._inside_heading:
            self._heading_parts.append(data)
        if self._link is not None:
            self._link.title_parts.append(data)

    def finish(self) -> None:
        self._finish_link()

    def _finish_link(self) -> None:
        link = self._link
        self._link = None
        if link is None or link.href is None:
            return

        url = link.href.strip()
        if not self._is_safe_url(url):
            return

        title = self._clean_text(link.title_parts) or self._clean_text(
            [link.title_attribute]
        ) or url
        self.records.append(BookmarkRecord(title, url, link.folder_path))

    @staticmethod
    def _clean_text(parts: list[str]) -> str:
        return " ".join(" ".join(parts).split())

    @staticmethod
    def _is_safe_url(url: str) -> bool:
        if not url or any(
            character.isspace() or ord(character) < 0x20 or ord(character) == 0x7F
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


def parse_bookmarks(source: str | bytes) -> list[BookmarkRecord]:
    """Parse Netscape bookmark HTML, ignoring invalid and duplicate links."""
    if isinstance(source, bytes):
        html = source.decode("utf-8-sig", errors="replace")
    elif isinstance(source, str):
        html = source
    else:
        raise TypeError("Bookmark HTML must be text or bytes")

    parser = _NetscapeBookmarkParser()
    parser.feed(html)
    parser.close()
    parser.finish()
    return parser.records
