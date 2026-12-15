#!/usr/bin/env python3
"""通过真实 ClipNest 服务验证搜索、筛选和收藏集书签导出。"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from smoke_bulk_url_capture import request_json, start_server, stop_server


TARGET_COLLECTION = "Search filter smoke target"
OTHER_COLLECTION = "Search filter smoke other"
TITLE_MARKER = "smoke-search-title-marker"
URL_MARKER = "smoke-search-url-marker"
NOTES_MARKER = "smoke-search-notes-marker"


class BookmarkParser(HTMLParser):
    """Collect folder headings and bookmark links from Netscape bookmark HTML."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.folder_headings: list[str] = []
        self.bookmarks: list[tuple[str, str]] = []
        self._heading_parts: list[str] | None = None
        self._active_link: tuple[str | None, list[str]] | None = None

    def handle_starttag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        if tag == "h3":
            self._heading_parts = []
        elif tag == "a":
            self._active_link = (dict(attrs).get("href"), [])

    def handle_endtag(self, tag: str) -> None:
        if tag == "h3" and self._heading_parts is not None:
            self.folder_headings.append("".join(self._heading_parts))
            self._heading_parts = None
        elif tag == "a" and self._active_link is not None:
            url, title_parts = self._active_link
            self.bookmarks.append(("".join(title_parts), url or ""))
            self._active_link = None

    def handle_data(self, data: str) -> None:
        if self._heading_parts is not None:
            self._heading_parts.append(data)
        if self._active_link is not None:
            self._active_link[1].append(data)


def snapshot_database(
    database_path: Path,
) -> dict[str, tuple[tuple[str, ...], tuple[tuple[Any, ...], ...]]]:
    """Capture all application tables in a stable representation."""

    snapshot: dict[str, tuple[tuple[str, ...], tuple[tuple[Any, ...], ...]]] = {}
    with sqlite3.connect(database_path) as connection:
        table_names = connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
        for (table_name,) in table_names:
            quoted_name = '"' + table_name.replace('"', '""') + '"'
            columns = tuple(
                row[1]
                for row in connection.execute(f"PRAGMA table_info({quoted_name})")
            )
            rows = tuple(
                sorted(
                    (tuple(row) for row in connection.execute(
                        f"SELECT * FROM {quoted_name}"
                    )),
                    key=repr,
                )
            )
            snapshot[table_name] = (columns, rows)
    return snapshot


def request_bytes(
    base_url: str,
    path: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
) -> tuple[bytes, dict[str, str]]:
    """Request raw bytes and normalized response headers from the live server."""

    body = (
        json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if payload is not None
        else None
    )
    request = Request(
        f"{base_url}{path}",
        data=body,
        method=method,
        headers={"Content-Type": "application/json"} if body is not None else {},
    )
    try:
        with urlopen(request, timeout=15) as response:
            headers = {
                name.lower(): value for name, value in response.headers.items()
            }
            return response.read(), headers
    except HTTPError as error:
        details = error.read().decode("utf-8", errors="replace")
        raise AssertionError(
            f"{method} {path} 返回 HTTP {error.code}: {details}"
        ) from error


def create_fixtures(base_url: str) -> tuple[dict[str, int], dict[str, int]]:
    collections: dict[str, int] = {}
    for key, name in (
        ("target", TARGET_COLLECTION),
        ("other", OTHER_COLLECTION),
    ):
        response = request_json(
            base_url,
            "/api/collections",
            method="POST",
            payload={"name": name},
        )
        assert isinstance(response, dict) and isinstance(response.get("id"), int), (
            f"收藏集创建响应异常：{response!r}"
        )
        collections[key] = response["id"]

    fixture_payloads: dict[str, dict[str, object]] = {
        "target": {
            "title": f"Title {TITLE_MARKER}",
            "url": f"https://alpha.example.test/articles/{URL_MARKER}",
            "notes": f"Notes {NOTES_MARKER}",
            "tags": ["search-smoke"],
            "collection_id": collections["target"],
        },
        "sibling": {
            "title": "Search filter sibling",
            "url": "https://beta.example.test/articles/sibling",
            "notes": "Search filter sibling notes",
            "tags": ["search-smoke"],
            "collection_id": collections["target"],
        },
        "other": {
            "title": "Search filter other collection",
            "url": "https://gamma.example.test/articles/other",
            "notes": "Search filter other notes",
            "tags": ["other"],
            "collection_id": collections["other"],
        },
        "unclassified": {
            "title": "Search filter unclassified",
            "url": "https://delta.example.test/articles/unclassified",
            "notes": "Search filter unclassified notes",
            "tags": ["other"],
        },
    }
    clips: dict[str, int] = {}
    for key, payload in fixture_payloads.items():
        response = request_json(
            base_url, "/api/clips", method="POST", payload=payload
        )
        assert isinstance(response, dict) and isinstance(response.get("id"), int), (
            f"剪藏创建响应异常：{response!r}"
        )
        clips[key] = response["id"]
    return collections, clips


def assert_api_results(
    base_url: str,
    clips: dict[str, int],
    params: dict[str, object],
    expected_keys: list[str],
) -> None:
    query = urlencode(params)
    path = f"/api/clips?{query}" if query else "/api/clips"
    response = request_json(base_url, path)
    assert isinstance(response, list), f"筛选响应不是列表：{response!r}"
    actual_ids = [item.get("id") for item in response]
    expected_ids = [clips[key] for key in expected_keys]
    assert len(actual_ids) == len(expected_ids) and set(actual_ids) == set(expected_ids), (
        f"筛选 {params!r} 返回 {actual_ids!r}，预期 {expected_ids!r}"
    )


def verify_search_and_filters(
    base_url: str, collections: dict[str, int], clips: dict[str, int]
) -> None:
    assert_api_results(base_url, clips, {}, ["unclassified", "other", "sibling", "target"])
    assert_api_results(base_url, clips, {"q": f"  {TITLE_MARKER.upper()}  "}, ["target"])
    assert_api_results(base_url, clips, {"q": URL_MARKER.upper()}, ["target"])
    assert_api_results(base_url, clips, {"q": f" {NOTES_MARKER} "}, ["target"])
    assert_api_results(
        base_url,
        clips,
        {"collection": collections["target"]},
        ["target", "sibling"],
    )
    assert_api_results(
        base_url,
        clips,
        {"collection": collections["target"], "q": NOTES_MARKER},
        ["target"],
    )
    assert_api_results(
        base_url,
        clips,
        {"source": " ALPHA.EXAMPLE.TEST "},
        ["target"],
    )
    assert_api_results(
        base_url,
        clips,
        {"collection": collections["target"], "source": "alpha.example.test"},
        ["target"],
    )
    assert_api_results(base_url, clips, {"q": "search-filter-no-such-result"}, [])


def verify_collection_export(
    base_url: str, collection_id: int, clips: dict[str, int]
) -> None:
    content, headers = request_bytes(
        base_url, f"/api/collections/{collection_id}/bookmarks.html"
    )
    assert headers.get("content-type") == "text/html; charset=utf-8", (
        f"导出 Content-Type 异常：{headers.get('content-type')!r}"
    )
    assert headers.get("x-clipnest-invalid-url-count") == "0", (
        f"导出无效网址计数异常：{headers.get('x-clipnest-invalid-url-count')!r}"
    )
    parser = BookmarkParser()
    parser.feed(content.decode("utf-8"))
    assert parser.folder_headings == [TARGET_COLLECTION], (
        f"导出收藏集标题异常：{parser.folder_headings!r}"
    )
    expected = [
        ("Title " + TITLE_MARKER, f"https://alpha.example.test/articles/{URL_MARKER}"),
        ("Search filter sibling", "https://beta.example.test/articles/sibling"),
    ]
    actual = [(title, url) for title, url in parser.bookmarks]
    assert actual == expected, f"导出书签异常：{actual!r}，预期 {expected!r}"
    assert all(
        value not in content.decode("utf-8")
        for value in (
            "Search filter other collection",
            "Search filter unclassified",
            "https://gamma.example.test/articles/other",
            "https://delta.example.test/articles/unclassified",
        )
    ), "导出包含了收藏集外的剪藏"
    assert clips["target"] != clips["sibling"]


def main() -> None:
    temp_parent = Path(os.environ.get("TMPDIR", tempfile.gettempdir()))
    temp_parent.mkdir(parents=True, exist_ok=True)
    server = None
    try:
        with tempfile.TemporaryDirectory(
            prefix="clipnest-search-filter-", dir=temp_parent
        ) as temp_dir:
            database_path = Path(temp_dir) / "clipnest.sqlite3"
            server, base_url = start_server(database_path)
            try:
                collections, clips = create_fixtures(base_url)
                before = snapshot_database(database_path)
                verify_search_and_filters(base_url, collections, clips)
                verify_collection_export(base_url, collections["target"], clips)
                after = snapshot_database(database_path)
                assert after == before, "搜索、筛选或 HTML 导出修改了 SQLite 数据"
            finally:
                active_exception = sys.exc_info()[0] is not None
                stderr = stop_server(server)
                if server.returncode != 0 and not active_exception:
                    raise AssertionError(
                        f"ClipNest 服务未正常退出（退出码 {server.returncode}）：\n{stderr}"
                    )
                if server.returncode != 0 and stderr:
                    print(stderr, file=sys.stderr)
            server = None
    finally:
        if server is not None:
            stop_server(server)
    print("搜索、筛选与收藏集 HTML 导出冒烟检查通过。")


if __name__ == "__main__":
    main()
