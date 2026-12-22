#!/usr/bin/env python3
"""通过真实 ClipNest 服务验证重复链接分组为只读操作。"""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
from pathlib import Path
from typing import Any

from smoke_bulk_url_capture import request_json, start_server, stop_server


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "examples" / "duplicate_bookmarks" / "bookmarks.json"


def load_bookmarks() -> list[dict[str, Any]]:
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    return [
        bookmark
        for folder in fixture["folders"]
        for bookmark in folder["bookmarks"]
    ]


def database_snapshot(database_path: Path) -> list[str]:
    with sqlite3.connect(database_path, timeout=10) as connection:
        return list(connection.iterdump())


def verify_duplicate_groups(
    base_url: str, database_path: Path, bookmarks: list[dict[str, Any]]
) -> int:
    created_bookmarks = [
        request_json(
            base_url,
            "/api/clips",
            method="POST",
            payload={
                "title": bookmark["title"],
                "url": bookmark["url"],
                "tags": bookmark["tags"],
                "notes": bookmark["notes"],
            },
        )
        for bookmark in bookmarks
    ]
    expected_groups: dict[str, list[dict[str, Any]]] = {}
    for clip in created_bookmarks:
        expected_groups.setdefault(clip["url"], []).append(clip)
    expected_groups = {
        url: clips for url, clips in expected_groups.items() if len(clips) > 1
    }
    assert expected_groups, "示例应至少包含一个重复 URL 组"

    before_read = database_snapshot(database_path)
    response = request_json(base_url, "/api/clips/duplicates")
    after_read = database_snapshot(database_path)

    groups = response.get("groups")
    assert isinstance(groups, list), f"重复分组响应异常：{response!r}"
    actual_groups = {group.get("url"): group for group in groups}
    assert set(actual_groups) == set(expected_groups), (
        f"分组 URL 不符合逐字比较规则：{actual_groups!r}"
    )
    expected_count = sum(len(clips) for clips in expected_groups.values())
    assert response.get("duplicate_count") == expected_count, response

    for url, expected_clips in expected_groups.items():
        group = actual_groups[url]
        assert group.get("count") == len(expected_clips), group
        actual_clips = {clip["id"]: clip for clip in group.get("clips", [])}
        expected_clips_by_id = {clip["id"]: clip for clip in expected_clips}
        assert actual_clips == expected_clips_by_id, (
            f"URL {url!r} 的收藏详情不完整或不匹配：{actual_clips!r}"
        )

    assert after_read == before_read, "GET /api/clips/duplicates 改写了 SQLite 数据"
    return expected_count


def main() -> None:
    bookmarks = load_bookmarks()
    temp_parent = Path(os.environ.get("TMPDIR") or tempfile.gettempdir())
    temp_parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix="clipnest-duplicate-bookmarks-", dir=temp_parent
    ) as temp_dir:
        database_path = Path(temp_dir) / "clipnest.sqlite3"
        server, base_url = start_server(database_path)
        try:
            duplicate_count = verify_duplicate_groups(base_url, database_path, bookmarks)
        finally:
            stop_server(server)
    print(
        f"重复收藏只读冒烟检查通过：{duplicate_count} 条重复收藏分组正确，"
        "非重复收藏已排除，读取前后 SQLite 数据未改写。"
    )


if __name__ == "__main__":
    main()
