"""Generic JSON bookmark export endpoint checks."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from urllib.parse import unquote

from fastapi.testclient import TestClient

from clipnest.app import create_app


class BookmarkJSONExportAPITests(unittest.TestCase):
    def test_exports_filtered_collection_and_selected_bookmarks(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            app = create_app(Path(directory) / "clipnest.sqlite3")
            try:
                with TestClient(app) as client:
                    collection = client.post(
                        "/api/collections", json={"name": "阅读与参考"}
                    ).json()
                    first = client.post(
                        "/api/clips",
                        json={
                            "title": "第一条",
                            "url": "https://example.test/first?a=1&b=2",
                            "tags": ["阅读", "参考"],
                            "notes": "保留中文备注。",
                            "content": "内容不应出现在书签导出中。",
                            "source_type": "link",
                            "collection_id": collection["id"],
                        },
                    ).json()
                    second = client.post(
                        "/api/clips",
                        json={
                            "title": "第二条",
                            "url": "https://example.test/second",
                            "source_type": "link",
                        },
                    ).json()
                    note = client.post(
                        "/api/clips",
                        json={
                            "title": "无链接笔记",
                            "content": "not a bookmark",
                            "source_type": "text",
                        },
                    ).json()

                    collection_response = client.get(
                        f"/api/collections/{collection['id']}/bookmarks.json"
                    )
                    filtered_response = client.get(
                        "/api/clips/bookmarks.json",
                        params={"collection": collection["id"]},
                    )
                    selected_response = client.get(
                        "/api/bookmarks.json",
                        params=[
                            ("clip_ids", str(first["id"])),
                            ("clip_ids", str(second["id"])),
                            ("clip_ids", str(note["id"])),
                        ],
                    )

                self.assert_export_response(
                    collection_response,
                    "阅读与参考.json",
                    [
                        {
                            "name": "阅读与参考",
                            "bookmarks": [
                                {
                                    "title": "第一条",
                                    "url": "https://example.test/first?a=1&b=2",
                                    "tags": ["参考", "阅读"],
                                    "notes": "保留中文备注。",
                                }
                            ],
                        }
                    ],
                    invalid_count=0,
                )
                self.assert_export_response(
                    filtered_response,
                    "当前筛选结果.json",
                    json.loads(collection_response.text)["folders"],
                    invalid_count=0,
                )
                self.assert_export_response(
                    selected_response,
                    "bookmarks-selected.json",
                    [
                        {
                            "name": "阅读与参考",
                            "bookmarks": [
                                {
                                    "title": "第一条",
                                    "url": "https://example.test/first?a=1&b=2",
                                    "tags": ["参考", "阅读"],
                                    "notes": "保留中文备注。",
                                }
                            ],
                        },
                        {
                            "name": "未分类",
                            "bookmarks": [
                                {
                                    "title": "第二条",
                                    "url": "https://example.test/second",
                                    "tags": [],
                                    "notes": "",
                                }
                            ],
                        },
                    ],
                    invalid_count=1,
                )
            finally:
                store = getattr(app.state, "collection_store", None)
                if store is not None:
                    store.close()

    def test_json_export_returns_422_without_valid_urls(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            app = create_app(Path(directory) / "clipnest.sqlite3")
            try:
                with TestClient(app) as client:
                    collection = client.post(
                        "/api/collections", json={"name": "纯文字"}
                    ).json()
                    created = client.post(
                        "/api/clips",
                        json={
                            "title": "纯文字笔记",
                            "content": "没有网页地址",
                            "source_type": "text",
                            "collection_id": collection["id"],
                        },
                    )
                    self.assertEqual(created.status_code, 201)
                    response = client.get(
                        f"/api/collections/{collection['id']}/bookmarks.json"
                    )

                self.assertEqual(response.status_code, 422)
                self.assertIn("有效", response.json()["detail"])
            finally:
                store = getattr(app.state, "collection_store", None)
                if store is not None:
                    store.close()

    def assert_export_response(
        self,
        response,
        filename: str,
        folders: list[dict[str, object]],
        invalid_count: int,
    ) -> None:
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            response.headers["content-type"], "application/json; charset=utf-8"
        )
        disposition = response.headers["content-disposition"]
        if "filename*=" in disposition:
            encoded_filename = disposition.split("filename*=UTF-8''", 1)[1]
            self.assertEqual(unquote(encoded_filename), filename)
        else:
            self.assertIn(f"filename={filename}", disposition)
        self.assertEqual(
            response.headers["x-clipnest-invalid-url-count"], str(invalid_count)
        )
        self.assertEqual(response.json(), {"folders": folders})
        self.assertIn("阅读", response.text)


if __name__ == "__main__":
    unittest.main()
