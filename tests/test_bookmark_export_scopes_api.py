"""API checks for all-library and nested collection bookmark exports."""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from fastapi.testclient import TestClient

from clipnest.app import create_app
from clipnest.bookmark_import import parse_bookmark_entries


class BookmarkExportScopeAPITests(unittest.TestCase):
    def test_all_and_nested_collection_exports_preserve_bookmark_fields(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            app = create_app(Path(directory) / "clipnest.sqlite3")
            try:
                with TestClient(app) as client:
                    root = client.post(
                        "/api/collections", json={"name": "阅读 & 研究"}
                    ).json()
                    child = client.post(
                        "/api/collections", json={"name": "阅读 & 研究 / 深入"}
                    ).json()
                    unrelated = client.post(
                        "/api/collections", json={"name": "阅读 & 研究扩展"}
                    ).json()

                    root_clip = client.post(
                        "/api/clips",
                        json={
                            "title": '中文 <标题> & "引号"',
                            "url": "https://example.test/书签?a=1&b=2",
                            "notes": "仅供收藏使用的私密备注",
                            "content": "仅供收藏使用的私密正文",
                            "source_type": "link",
                            "collection_id": root["id"],
                        },
                    ).json()
                    child_clip = client.post(
                        "/api/clips",
                        json={
                            "title": "子文件夹书签",
                            "url": "https://example.test/child",
                            "source_type": "link",
                            "collection_id": child["id"],
                        },
                    ).json()
                    unrelated_clip = client.post(
                        "/api/clips",
                        json={
                            "title": "不相关收藏集书签",
                            "url": "https://example.test/unrelated",
                            "source_type": "link",
                            "collection_id": unrelated["id"],
                        },
                    ).json()

                    before = app.state.collection_store.list_clips()
                    current_only = client.get(
                        f"/api/collections/{root['id']}/bookmarks.html"
                    )
                    descendants = client.get(
                        f"/api/collections/{root['id']}/bookmarks.html",
                        params={"include_descendants": "true"},
                    )
                    all_bookmarks = client.get("/api/bookmarks.html")
                    after = app.state.collection_store.list_clips()

                self.assertEqual(current_only.status_code, 200, current_only.text)
                self.assertEqual(descendants.status_code, 200, descendants.text)
                self.assertEqual(all_bookmarks.status_code, 200, all_bookmarks.text)
                self.assertEqual(before, after)

                current_records = parse_bookmark_entries(current_only.content)
                self.assertEqual(
                    [(record.title, record.url, record.folder_path) for record in current_records],
                    [
                        (
                            '中文 <标题> & "引号"',
                            "https://example.test/书签?a=1&b=2",
                            ("阅读 & 研究",),
                        )
                    ],
                )

                descendant_records = parse_bookmark_entries(descendants.content)
                self.assertEqual(
                    {(record.title, record.url, record.folder_path) for record in descendant_records},
                    {
                        (
                            '中文 <标题> & "引号"',
                            "https://example.test/书签?a=1&b=2",
                            ("阅读 & 研究",),
                        ),
                        (
                            "子文件夹书签",
                            "https://example.test/child",
                            ("阅读 & 研究", "深入"),
                        ),
                    },
                )
                self.assertNotIn("不相关收藏集书签", descendants.text)
                self.assertNotIn("仅供收藏使用的私密备注", descendants.text)
                self.assertNotIn("仅供收藏使用的私密正文", descendants.text)

                all_records = parse_bookmark_entries(all_bookmarks.content)
                self.assertEqual(
                    {record.url for record in all_records},
                    {
                        root_clip["url"],
                        child_clip["url"],
                        unrelated_clip["url"],
                    },
                )

                created_at = datetime.fromisoformat(root_clip["created_at"])
                self.assertIn(f'ADD_DATE="{int(created_at.timestamp())}"', descendants.text)
            finally:
                store = getattr(app.state, "collection_store", None)
                if store is not None:
                    store.close()

    def test_empty_collection_scope_returns_clear_chinese_feedback(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            app = create_app(Path(directory) / "clipnest.sqlite3")
            try:
                with TestClient(app) as client:
                    collection = client.post(
                        "/api/collections", json={"name": "空收藏集"}
                    ).json()
                    response = client.get(
                        f"/api/collections/{collection['id']}/bookmarks.html",
                        params={"include_descendants": "true"},
                    )

                self.assertEqual(response.status_code, 422)
                detail = response.json()["detail"]
                self.assertIn("收藏集", detail)
                self.assertIn("有效", detail)
                self.assertIn("链接", detail)
            finally:
                store = getattr(app.state, "collection_store", None)
                if store is not None:
                    store.close()


if __name__ == "__main__":
    unittest.main()
