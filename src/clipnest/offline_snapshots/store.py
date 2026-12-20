"""Readable web-page extraction and SQLite-backed offline snapshots."""

from __future__ import annotations

import sqlite3
import threading
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


_SKIP_TAGS = {"script", "style", "noscript", "svg", "nav", "header", "footer", "aside", "form"}
_BLOCK_TAGS = {
    "address", "article", "blockquote", "br", "dd", "div", "dl", "dt", "figcaption",
    "figure", "h1", "h2", "h3", "h4", "h5", "h6", "hr", "li", "main", "ol",
    "p", "pre", "section", "table", "tr", "ul",
}


class _PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title_parts: list[str] = []
        self.body_parts: list[str] = []
        self.article_parts: list[str] = []
        self._title = False
        self._title_seen = False
        self._skip_depth = 0
        self._article_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.casefold()
        if tag == "title":
            self._title = True
            self._title_seen = True
        if tag in _SKIP_TAGS:
            self._skip_depth += 1
        if tag in {"article", "main"}:
            self._article_depth += 1
        if tag in _BLOCK_TAGS:
            self._append("\n")

    def handle_endtag(self, tag: str) -> None:
        tag = tag.casefold()
        if tag == "title":
            self._title = False
        if tag in _SKIP_TAGS and self._skip_depth:
            self._skip_depth -= 1
        if tag in {"article", "main"} and self._article_depth:
            self._article_depth -= 1
        if tag in _BLOCK_TAGS:
            self._append("\n")

    def handle_data(self, data: str) -> None:
        if self._title:
            self.title_parts.append(data)
        if not self._skip_depth:
            self._append(data)

    def _append(self, value: str) -> None:
        if self._skip_depth or (self._title_seen and self._title):
            return
        self.body_parts.append(value)
        if self._article_depth:
            self.article_parts.append(value)

    @staticmethod
    def _clean(parts: list[str]) -> str:
        lines = [" ".join(line.split()) for line in "".join(parts).splitlines()]
        return "\n".join(line for line in lines if line)

    def title(self) -> str:
        return " ".join(" ".join(self.title_parts).split())[:300]

    def content(self) -> str:
        article = self._clean(self.article_parts)
        return article if len(article) >= 80 else self._clean(self.body_parts)


def fetch_page(url: str) -> dict[str, str]:
    """Fetch a web page and return its title and readable text content."""
    candidate = url.strip()
    if not candidate:
        raise ValueError("请提供网页链接")
    parsed = urlsplit(candidate)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise ValueError("离线正文仅支持有效的 http 或 https 网页链接")

    request = Request(
        candidate,
        headers={"User-Agent": "ClipNest/1.0", "Accept": "text/html,*/*;q=0.8"},
    )
    try:
        with urlopen(request, timeout=8) as response:
            if response.headers.get_content_type() != "text/html":
                raise ValueError("网页没有返回 HTML 正文")
            body = response.read(3_000_000)
            charset = response.headers.get_content_charset() or "utf-8"
    except (HTTPError, URLError, TimeoutError, OSError) as exc:
        raise ValueError("抓取网页正文失败，请检查链接或稍后重试") from exc

    parser = _PageParser()
    try:
        parser.feed(body.decode(charset, errors="replace"))
    except LookupError:
        parser.feed(body.decode("utf-8", errors="replace"))
    title = parser.title()
    content = parser.content()
    if not content:
        raise ValueError("网页中没有可保存的正文")
    return {"url": candidate, "title": title or parsed.hostname or candidate, "content": content}


class SnapshotStore:
    """Store one offline text snapshot per clip in the clip database."""

    def __init__(self, database_path: str | Path, *, initialize: bool = True) -> None:
        self.database_path = str(database_path)
        if self.database_path != ":memory:" and not self.database_path.startswith("file:"):
            self.database_path = str(Path(self.database_path).expanduser())
        self._lock = threading.RLock()
        self._memory_connection = (
            sqlite3.connect(":memory:", check_same_thread=False, timeout=10)
            if self.database_path == ":memory:"
            else None
        )
        if initialize:
            self._initialize()

    def _connect(self) -> sqlite3.Connection:
        if self._memory_connection is not None:
            return self._memory_connection
        return sqlite3.connect(
            self.database_path,
            uri=self.database_path.startswith("file:"),
            timeout=10,
        )

    def _initialize(self) -> None:
        with self._lock, self._connect() as connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS offline_snapshots ("
                "clip_id INTEGER PRIMARY KEY, title TEXT NOT NULL, source_url TEXT NOT NULL, "
                "content TEXT NOT NULL, saved_at TEXT NOT NULL)"
            )

    def save_snapshot(self, clip_id: int, url: str, title: str = "") -> dict[str, object]:
        page = fetch_page(url)
        saved_at = datetime.now(UTC).isoformat(timespec="seconds")
        snapshot_title = title.strip() or page["title"] or page["url"]
        with self._lock, self._connect() as connection:
            connection.execute(
                "INSERT INTO offline_snapshots (clip_id, title, source_url, content, saved_at) "
                "VALUES (?, ?, ?, ?, ?) ON CONFLICT(clip_id) DO UPDATE SET "
                "title = excluded.title, source_url = excluded.source_url, "
                "content = excluded.content, saved_at = excluded.saved_at",
                (clip_id, snapshot_title, page["url"], page["content"], saved_at),
            )
        snapshot = self.load_snapshot(clip_id)
        assert snapshot is not None
        return snapshot

    def load_snapshot(self, clip_id: int) -> dict[str, object] | None:
        with self._lock, self._connect() as connection:
            connection.row_factory = sqlite3.Row
            if connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' "
                "AND name = 'offline_snapshots'"
            ).fetchone() is None:
                return None
            row = connection.execute(
                "SELECT clip_id, title, source_url, content, saved_at "
                "FROM offline_snapshots WHERE clip_id = ?",
                (clip_id,),
            ).fetchone()
        return dict(row) if row else None
