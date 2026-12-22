#!/usr/bin/env python3
"""Verify real JSON bookmark export and restore through the HTTP API."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

from smoke_clipnest_bookmark_json_export import (
    BOOKMARK,
    assert_export,
    create_bookmark,
    download_json,
)
from smoke_code_snippet_preview import request_json, start_server, stop_server


def preview_and_restore(base_url: str, content: str) -> dict[str, Any]:
    payload = {
        "json_backup": json.loads(content),
        "folder_mode": "tags",
        "duplicate_mode": "skip",
    }
    preview = request_json(
        base_url,
        "/api/bookmark-import/preview",
        method="POST",
        payload=payload,
    )
    assert isinstance(preview, dict), preview
    assert preview.get("total_count") == 2, preview
    assert preview.get("valid_count") == 1, preview
    assert preview.get("invalid_count") == 1, preview
    assert preview.get("importable_count") == 1, preview
    assert preview.get("duplicate_count") == 0, preview

    clips_before_confirm = request_json(base_url, "/api/clips")
    assert clips_before_confirm == [], clips_before_confirm

    result = request_json(
        base_url,
        "/api/bookmark-import/confirm",
        method="POST",
        payload=payload,
    )
    assert isinstance(result, dict), result
    assert result.get("imported_count") == 1, result
    assert result.get("updated_count") == 0, result
    assert result.get("skipped_count") == 1, result
    assert result.get("invalid_count") == 1, result

    clips = request_json(base_url, "/api/clips")
    assert isinstance(clips, list) and len(clips) == 1, clips
    restored = clips[0]
    assert restored.get("title") == BOOKMARK["title"], restored
    assert restored.get("url") == BOOKMARK["url"], restored
    assert restored.get("notes") == BOOKMARK["notes"], restored
    assert set(restored.get("tags", [])) == {*BOOKMARK["tags"], "未分类"}, restored
    return result


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="clipnest-bookmark-json-restore-") as directory:
        temporary_path = Path(directory)
        source_server, source_url = start_server(temporary_path / "source.sqlite3")
        try:
            source_clip_id = create_bookmark(source_url)
            filename, exported_content = download_json(source_url, source_clip_id)
            assert_export(exported_content, source_clip_id)
        finally:
            source_log = stop_server(source_server)
        if source_log.strip():
            print(source_log.rstrip())

        exported = json.loads(exported_content)
        exported["folders"][0]["bookmarks"].append(
            {
                "title": "无效书签：脚本 URL",
                "url": "javascript:alert('not importable')",
                "tags": ["无效记录"],
                "notes": "此记录应预览为无效并跳过。",
            }
        )
        restore_content = json.dumps(exported, ensure_ascii=False)

        restore_server, restore_url = start_server(
            temporary_path / "restore.sqlite3"
        )
        try:
            result = preview_and_restore(restore_url, restore_content)
        finally:
            restore_log = stop_server(restore_server)
        if restore_log.strip():
            print(restore_log.rstrip())

    print(
        f"PASS: {filename} JSON previewed 1 valid + 1 invalid bookmark; "
        f"imported {result['imported_count']}, skipped {result['skipped_count']}; "
        "GET /api/clips verified 1 restored clip with title, URL, tags, and notes."
    )


if __name__ == "__main__":
    main()
