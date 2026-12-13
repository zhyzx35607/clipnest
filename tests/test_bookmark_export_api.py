"""Collection bookmark export endpoint checks."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from urllib.parse import quote

from fastapi.testclient import TestClient

from clipnest.app import create_app


class BookmarkExportAPITests(unittest.TestCase):
    def test_download_is_utf8_attachment_in_collection_order(self) -> None:
        collection_name = "阅读计划 Export"
        with tempfile.TemporaryDirectory() as directory:
            app = create_app(Path(directory) / "clipnest.sqlite3")
            try:
                with TestClient(app) as client:
                    collection = client.post(
                        "/api/collections", json={"name": collection_name}
                    ).json()
                    clip_ids = []
                    for title, url in (
                        ("第一条", "https://example.test/first"),
                        ("第二条", "https://example.test/second"),
                    ):
                        response = client.post(
                            "/api/clips",
                            json={
                                "title": title,
                                "url": url,
                                "source_type": "link",
                                "collection_id": collection["id"],
                            },
                        )
                        self.assertEqual(response.status_code, 201, response.text)
                        clip_ids.append(response.json()["id"])

                    reorder_response = client.put(
                        f"/api/collections/{collection['id']}/clips/order",
                        json={"clip_ids": list(reversed(clip_ids))},
                    )
                    self.assertEqual(reorder_response.status_code, 200)

                    response = client.get(
                        f"/api/collections/{collection['id']}/bookmarks.html"
                    )

                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(
                    response.headers["content-type"], "text/html; charset=utf-8"
                )
                self.assertEqual(
                    response.headers["content-disposition"],
                    "attachment; filename*=UTF-8''"
                    f"{quote(collection_name + '.html', safe='')}",
                )
                self.assertEqual(response.headers["x-clipnest-invalid-url-count"], "0")
                html = response.text
                self.assertLess(
                    html.index("https://example.test/second"),
                    html.index("https://example.test/first"),
                )
            finally:
                store = getattr(app.state, "collection_store", None)
                if store is not None:
                    store.close()

    def test_download_counts_and_omits_items_without_urls(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            app = create_app(Path(directory) / "clipnest.sqlite3")
            try:
                with TestClient(app) as client:
                    collection = client.post(
                        "/api/collections", json={"name": "混合收藏"}
                    ).json()
                    valid_response = client.post(
                        "/api/clips",
                        json={
                            "title": "有效链接",
                            "url": "https://example.test/valid",
                            "source_type": "link",
                            "collection_id": collection["id"],
                        },
                    )
                    self.assertEqual(valid_response.status_code, 201)
                    invalid_response = client.post(
                        "/api/clips",
                        json={
                            "title": "没有链接的文字剪藏",
                            "content": "纯文字内容",
                            "source_type": "text",
                            "collection_id": collection["id"],
                        },
                    )
                    self.assertEqual(invalid_response.status_code, 201)

                    response = client.get(
                        f"/api/collections/{collection['id']}/bookmarks.html"
                    )

                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.headers["x-clipnest-invalid-url-count"], "1")
                self.assertIn("https://example.test/valid", response.text)
                self.assertNotIn("没有链接的文字剪藏", response.text)
            finally:
                store = getattr(app.state, "collection_store", None)
                if store is not None:
                    store.close()

    def test_download_returns_422_when_collection_has_no_valid_urls(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            app = create_app(Path(directory) / "clipnest.sqlite3")
            try:
                with TestClient(app) as client:
                    collection = client.post(
                        "/api/collections", json={"name": "文字收藏"}
                    ).json()
                    clip_response = client.post(
                        "/api/clips",
                        json={
                            "title": "纯文字笔记",
                            "content": "没有网页地址",
                            "source_type": "text",
                            "collection_id": collection["id"],
                        },
                    )
                    self.assertEqual(clip_response.status_code, 201)

                    response = client.get(
                        f"/api/collections/{collection['id']}/bookmarks.html"
                    )

                self.assertEqual(response.status_code, 422)
                detail = response.json()["detail"]
                self.assertIn("有效", detail)
                self.assertIn("链接", detail)
            finally:
                store = getattr(app.state, "collection_store", None)
                if store is not None:
                    store.close()


if __name__ == "__main__":
    unittest.main()
