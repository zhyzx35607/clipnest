"""Selected Markdown export reuses saved snapshots without writing to SQLite."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
import zipfile
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from typing import Iterator
from unittest.mock import patch

from fastapi.testclient import TestClient

from clipnest.app import create_app


@contextmanager
def _client() -> Iterator[tuple[TestClient, Path]]:
    with tempfile.TemporaryDirectory() as directory:
        database = Path(directory) / "clipnest.sqlite3"
        app = create_app(database)
        try:
            with TestClient(app) as client:
                yield client, database
        finally:
            for name in ("snippet_template_store", "collection_store"):
                store = getattr(app.state, name, None)
                if store is not None:
                    store.close()


def _database_dump(database: Path) -> str:
    with sqlite3.connect(database) as connection:
        return "\n".join(connection.iterdump())


class MarkdownSnapshotExportAPITests(unittest.TestCase):
    def test_snapshot_search_exports_saved_body_and_original_url_without_writes(self) -> None:
        with _client() as (client, database):
            snapshot_content = "SNAPSHOT-SEARCH-MARKER：已保存的中文快照正文。\n第二段。"
            original_url = "https://example.test/offline?ref=original&view=reader"
            clips = []
            for title, content in (("离线文章", ""), ("正文优先文章", "原有正文优先。")):
                response = client.post(
                    "/api/clips",
                    json={
                        "title": title,
                        "url": original_url if not clips else "https://example.test/body",
                        "content": content,
                        "source_type": "web",
                        "tags": ["快照导出"],
                        "notes": "保留备注。",
                    },
                )
                self.assertEqual(response.status_code, 201, response.text)
                clips.append(response.json())
            for clip, content in zip(clips, (snapshot_content, "不应覆盖原有正文的快照。"), strict=True):
                with patch(
                    "clipnest.offline_snapshots.store.fetch_page",
                    return_value={
                        "url": "https://redirected.test/snapshot-source",
                        "title": "快照标题不能覆盖原条目标题",
                        "content": content,
                    },
                ):
                    response = client.post(f"/api/clips/{clip['id']}/snapshot")
                self.assertEqual(response.status_code, 200, response.text)

            search = client.get("/api/clips", params={"q": "SNAPSHOT-SEARCH-MARKER"})
            self.assertEqual(search.status_code, 200, search.text)
            self.assertEqual([clip["id"] for clip in search.json()], [clips[0]["id"]])
            self.assertEqual(search.json()[0]["match_target"], "snapshot")
            payload = {"clip_ids": [clips[0]["id"]], "format": "markdown"}
            before_export = _database_dump(database)

            with (
                patch("clipnest.offline_snapshots.store.fetch_page", side_effect=AssertionError("不得联网")),
                patch("clipnest.offline_snapshots.store.SnapshotStore.save_snapshot", side_effect=AssertionError("不得保存快照")),
                patch("clipnest.offline_snapshots.store.SnapshotStore._initialize", side_effect=AssertionError("不得初始化快照表")),
            ):
                preview = client.post("/api/bundle-export/preview", json=payload)
                self.assertEqual(preview.status_code, 200, preview.text)
                self.assertEqual(preview.json()["items"][0]["content"], snapshot_content)
                download = client.post("/api/bundle-export/download", json=payload)
                self.assertEqual(download.status_code, 200, download.text)
                markdown = download.content.decode("utf-8")
                self.assertIn("## 1. 离线文章", markdown)
                self.assertIn(f"### 已保存正文\n\n{snapshot_content}", markdown)
                self.assertIn(f"](<{original_url}>)", markdown)
                self.assertIn("### 备注\n\n保留备注。", markdown)
                self.assertNotIn("redirected.test", markdown)
                self.assertNotIn("正文优先文章", markdown)
                self.assertNotIn("未保存网页正文", markdown)

                json_download = client.post(
                    "/api/bundle-export/download",
                    json={"clip_ids": [clips[0]["id"]], "format": "json"},
                )
                self.assertEqual(json_download.status_code, 200, json_download.text)
                self.assertEqual(
                    json.loads(json_download.content)["收藏内容"][0]["正文"], ""
                )

                zip_download = client.post(
                    "/api/bundle-export/download",
                    json={"clip_ids": [clips[0]["id"]], "format": "zip"},
                )
                self.assertEqual(zip_download.status_code, 200, zip_download.text)
                with zipfile.ZipFile(BytesIO(zip_download.content)) as archive:
                    zip_index = json.loads(archive.read("索引.json"))
                self.assertEqual(zip_index["收藏内容"][0]["正文"], "")

                priority = client.post(
                    "/api/bundle-export/download",
                    json={"clip_ids": [clips[1]["id"]], "format": "markdown"},
                )
                self.assertEqual(priority.status_code, 200, priority.text)
                self.assertIn("### 已保存正文\n\n原有正文优先。", priority.text)
                self.assertNotIn("不应覆盖原有正文的快照", priority.text)

            self.assertEqual(_database_dump(database), before_export)

    def test_missing_snapshot_does_not_create_table_or_change_database(self) -> None:
        with _client() as (client, database):
            created = client.post(
                "/api/clips",
                json={"url": "https://example.test/no-body", "source_type": "link"},
            )
            self.assertEqual(created.status_code, 201, created.text)
            payload = {"clip_ids": [created.json()["id"]], "format": "markdown"}
            before_export = _database_dump(database)
            self.assertNotIn("CREATE TABLE offline_snapshots", before_export)

            with patch("clipnest.offline_snapshots.store.fetch_page", side_effect=AssertionError("不得联网")):
                response = client.post("/api/bundle-export/download", json=payload)

            self.assertEqual(response.status_code, 200, response.text)
            self.assertIn("仅保存了链接，未保存网页正文。", response.text)
            self.assertEqual(_database_dump(database), before_export)


if __name__ == "__main__":
    unittest.main()
