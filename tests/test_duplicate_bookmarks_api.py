"""Duplicate bookmark listing endpoint checks."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from clipnest.app import create_app


class DuplicateBookmarksAPITests(unittest.TestCase):
    def test_lists_complete_duplicate_bookmarks_without_database_changes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            app = create_app(Path(directory) / "clipnest.sqlite3")
            try:
                with TestClient(app) as client:
                    bookmark_payloads = (
                        {
                            "url": "https://example.test/shared",
                            "title": "重复收藏甲",
                            "tags": ["阅读", "中文"],
                            "content": "第一条收藏的正文内容。",
                            "notes": "第一条收藏的备注。",
                            "source_type": "link",
                            "send_to_inbox": True,
                        },
                        {
                            "url": "https://example.test/shared",
                            "title": "重复收藏乙",
                            "tags": ["稍后阅读"],
                            "content": "第二条收藏的正文内容。",
                            "notes": "第二条收藏的备注。",
                            "source_type": "web",
                        },
                    )
                    created_bookmarks = {}
                    for payload in bookmark_payloads:
                        create_response = client.post("/api/clips", json=payload)
                        self.assertEqual(
                            create_response.status_code,
                            201,
                            create_response.text,
                        )
                        bookmark = create_response.json()
                        created_bookmarks[bookmark["id"]] = bookmark

                    unrelated_response = client.post(
                        "/api/clips",
                        json={
                            "url": "https://example.test/unique",
                            "title": "不重复的收藏",
                            "notes": "这条不应出现在重复分组里。",
                        },
                    )
                    self.assertEqual(unrelated_response.status_code, 201)

                    store = app.state.collection_store
                    changes_before_request = store._connection.total_changes
                    response = client.get("/api/clips/duplicates")
                    changes_after_request = store._connection.total_changes

                self.assertEqual(response.status_code, 200, response.text)
                result = response.json()
                self.assertEqual(result["duplicate_count"], 2)
                self.assertEqual(len(result["groups"]), 1)
                group = result["groups"][0]
                self.assertEqual(group["url"], "https://example.test/shared")
                self.assertEqual(group["count"], 2)
                self.assertEqual(
                    {bookmark["id"]: bookmark for bookmark in group["clips"]},
                    created_bookmarks,
                )
                self.assertEqual(changes_after_request, changes_before_request)
            finally:
                store = getattr(app.state, "collection_store", None)
                if store is not None:
                    store.close()
