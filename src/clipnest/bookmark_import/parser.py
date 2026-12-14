"""Parse Netscape-format HTML bookmarks into importable records."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from html.parser import HTMLParser
from urllib.parse import urlsplit


@dataclass(frozen=True)
class BookmarkRecord:
    title: str
    url: str
    folder_path: tuple[str, ...]
    description: str = ""
    valid: bool = True


@dataclass
class _Link:
    href: str | None
    title_attribute: str
    description_attribute: str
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
        self._inside_description = False
        self._description_index: int | None = None
        self._description_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.casefold()
        values = dict(attrs)
        if tag in {"dt", "dl", "a", "h3"}:
            self._finish_description()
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
                description_attribute=(
                    values.get("description") or values.get("desc") or ""
                ),
                folder_path=tuple(self._folders),
            )
        elif tag == "dd":
            if self._link is not None:
                self._finish_link()
            self._inside_description = True
            self._description_index = len(self.records) - 1 if self.records else None
            self._description_parts = []

    def handle_endtag(self, tag: str) -> None:
        tag = tag.casefold()
        if tag == "h3" and self._inside_heading:
            self._inside_heading = False
            folder_name = self._clean_text(self._heading_parts)
            self._pending_folder = folder_name or None
        elif tag == "dd":
            self._finish_description()
        elif tag == "dl" and self._folder_lists:
            self._finish_description()
            if self._folder_lists.pop() and self._folders:
                self._folders.pop()
        elif tag == "a":
            self._finish_link()

    def handle_data(self, data: str) -> None:
        if self._inside_description:
            self._description_parts.append(data)
        elif self._inside_heading:
            self._heading_parts.append(data)
        elif self._link is not None:
            self._link.title_parts.append(data)

    def finish(self) -> None:
        self._finish_link()
        self._finish_description()

    def _finish_link(self) -> None:
        link = self._link
        self._link = None
        if link is None:
            return

        url = (link.href or "").strip()
        valid = self._is_safe_url(url)

        title = self._clean_text(link.title_parts) or self._clean_text(
            [link.title_attribute]
        ) or url
        description = self._clean_text([link.description_attribute])
        self.records.append(
            BookmarkRecord(title, url, link.folder_path, description, valid)
        )

    def _finish_description(self) -> None:
        if not self._inside_description:
            return
        description = self._clean_text(self._description_parts)
        if self._description_index is not None and description:
            record = self.records[self._description_index]
            if not record.description:
                self.records[self._description_index] = replace(
                    record, description=description
                )
        self._inside_description = False
        self._description_index = None
        self._description_parts = []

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


def parse_bookmark_entries(source: str | bytes) -> list[BookmarkRecord]:
    """Parse all Netscape bookmark anchors, retaining invalid URLs for review."""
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


def parse_bookmarks(source: str | bytes) -> list[BookmarkRecord]:
    """Parse valid Netscape bookmarks, ignoring invalid links."""
    return [record for record in parse_bookmark_entries(source) if record.valid]
