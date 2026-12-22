#!/usr/bin/env python3
"""Verify bookmark fields in the real ClipNest JSON download."""

from __future__ import annotations

import json
import re
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import unquote
from urllib.request import Request, urlopen

from smoke_code_snippet_preview import request_json, start_server, stop_server


BOOKMARK = {
    "title": "中文书签 JSON 导出烟测",
    "url": "https://docs.example.test/guides/bookmark-json?source=smoke&lang=zh",
    "content": "BODY_SECRET_SENTINEL credentials: smoke-user smoke-password",
    "notes": "保留这条备注：JSON 下载应包含中文和标点。",
    "tags": ["导出烟测", "书签 JSON"],
}
EXPECTED_FILENAME = "bookmarks-selected.json"


def create_bookmark(base_url: str) -> int:
    created = request_json(
        base_url,
        "/api/clips",
        method="POST",
        payload={**BOOKMARK, "source_type": "link"},
    )
    assert isinstance(created, dict) and isinstance(created.get("id"), int), created
    for field in ("title", "url", "content", "notes"):
        assert created.get(field) == BOOKMARK[field], created
    assert set(created.get("tags", [])) == set(BOOKMARK["tags"]), created
    return created["id"]


def download_json(base_url: str, clip_id: int) -> tuple[str, str]:
    request = Request(
        f"{base_url}/api/bookmarks.json?clip_ids={clip_id}",
        method="GET",
    )
    with urlopen(request, timeout=15) as response:
        assert response.status == 200, response.status
        assert response.headers.get_content_type() == "application/json", response.headers
        assert response.headers.get_content_charset() == "utf-8", response.headers
        disposition = response.headers.get("Content-Disposition", "")
        assert "attachment" in disposition.lower(), disposition
        encoded_filename = re.search(r"filename\*=UTF-8''([^;]+)", disposition, re.I)
        if encoded_filename is not None:
            filename = unquote(encoded_filename.group(1))
        else:
            ordinary_filename = re.search(r'filename="?([^";]+)', disposition, re.I)
            assert ordinary_filename is not None, disposition
            filename = ordinary_filename.group(1)
        assert response.headers.get("X-ClipNest-Invalid-URL-Count") == "0", response.headers
        content = response.read().decode("utf-8")
    assert filename == EXPECTED_FILENAME, filename
    return filename, content


def assert_export(content: str, clip_id: int) -> None:
    exported = json.loads(content)
    assert isinstance(exported, dict), exported
    assert set(exported) == {"folders"}, exported
    folders = exported["folders"]
    assert isinstance(folders, list) and len(folders) == 1, folders
    folder = folders[0]
    assert isinstance(folder, dict) and set(folder) == {"name", "bookmarks"}, folder
    assert folder["name"] == "未分类", folder
    records = folder["bookmarks"]
    assert isinstance(records, list) and len(records) == 1, records
    record: dict[str, Any] = records[0]
    assert set(record) == {"title", "url", "tags", "notes"}, record
    assert record["title"] == BOOKMARK["title"], record
    assert record["url"] == BOOKMARK["url"], record
    assert set(record["tags"]) == set(BOOKMARK["tags"]), record
    assert record["notes"] == BOOKMARK["notes"], record
    assert BOOKMARK["content"] not in content, content


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="clipnest-bookmark-json-") as directory:
        database_path = Path(directory) / "clipnest.sqlite3"
        server, base_url = start_server(database_path)
        try:
            clip_id = create_bookmark(base_url)
            filename, content = download_json(base_url, clip_id)
            assert_export(content, clip_id)
        finally:
            server_log = stop_server(server)
        if server_log.strip():
            print(server_log.rstrip())
    print(
        f"PASS: GET JSON download {filename} contains bookmark {clip_id}, "
        "including title, URL, tags, and notes without body or credentials."
    )


if __name__ == "__main__":
    main()
