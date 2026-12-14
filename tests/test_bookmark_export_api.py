"""Collection bookmark export endpoint checks."""

from __future__ import annotations

import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote

from fastapi.testclient import TestClient

from clipnest.app import create_app


class BookmarkHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.folders: list[tuple[str, list[tuple[str, str]]]] = []
        self._current_folder: tuple[str, list[tuple[str, str]]] | None = None
        self._folder_title: str | None = None
        self._current_link: list[str] | None = None

    def handle_starttag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        if tag == "h3":
            self._folder_title = ""
        elif tag == "a":
            self._current_link = [dict(attrs).get("href") or "", ""]

    def handle_data(self, data: str) -> None:
        if self._folder_title is not None:
            self._folder_title += data
        elif self._current_link is not None:
            self._current_link[1] += data

    def handle_endtag(self, tag: str) -> None:
        if tag == "h3" and self._folder_title is not None:
            self._current_folder = (self._folder_title, [])
            self.folders.append(self._current_folder)
            self._folder_title = None
        elif tag == "a" and self._current_link is not None:
            if self._current_folder is not None:
                self._current_folder[1].append(tuple(self._current_link))
            self._current_link = None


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

    def test_download_selected_items_keeps_collection_folder_and_rejects_foreign_ids(
        self,
    ) -> None:
        collection_name = "Selected <Folder>"
        with tempfile.TemporaryDirectory() as directory:
            app = create_app(Path(directory) / "clipnest.sqlite3")
            try:
                with TestClient(app) as client:
                    collection = client.post(
                        "/api/collections", json={"name": collection_name}
                    ).json()
                    foreign_collection = client.post(
                        "/api/collections", json={"name": "Other folder"}
                    ).json()

                    clip_ids = {}
                    for collection_id, title, url in (
                        (
                            collection["id"],
                            "First selected",
                            "https://example.test/first-selected",
                        ),
                        (
                            collection["id"],
                            "Not selected",
                            "https://example.test/not-selected",
                        ),
                        (
                            collection["id"],
                            "Second selected",
                            "https://example.test/second-selected",
                        ),
                        (
                            foreign_collection["id"],
                            "Foreign clip",
                            "https://example.test/foreign",
                        ),
                    ):
                        response = client.post(
                            "/api/clips",
                            json={
                                "title": title,
                                "url": url,
                                "source_type": "link",
                                "collection_id": collection_id,
                            },
                        )
                        self.assertEqual(response.status_code, 201, response.text)
                        clip_ids[title] = response.json()["id"]

                    response = client.get(
                        f"/api/collections/{collection['id']}/bookmarks.html",
                        params={
                            "clip_ids": [
                                clip_ids["Second selected"],
                                clip_ids["First selected"],
                            ]
                        },
                    )
                    foreign_response = client.get(
                        f"/api/collections/{collection['id']}/bookmarks.html",
                        params={
                            "clip_ids": [
                                clip_ids["First selected"],
                                clip_ids["Foreign clip"],
                            ]
                        },
                    )

                self.assertEqual(response.status_code, 200, response.text)
                self.assertIn(
                    f"<DT><H3>{collection_name.replace('<', '&lt;').replace('>', '&gt;')}</H3>",
                    response.text,
                )
                self.assertLess(
                    response.text.index("https://example.test/first-selected"),
                    response.text.index("https://example.test/second-selected"),
                )
                self.assertNotIn("https://example.test/not-selected", response.text)
                self.assertNotIn("https://example.test/foreign", response.text)
                self.assertEqual(foreign_response.status_code, 422)
                self.assertIn("不属于该收藏集", foreign_response.json()["detail"])
            finally:
                store = getattr(app.state, "collection_store", None)
                if store is not None:
                    store.close()

    def test_global_download_groups_selected_items_and_deduplicates_ids(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            app = create_app(Path(directory) / "clipnest.sqlite3")
            try:
                with TestClient(app) as client:
                    first_collection = client.post(
                        "/api/collections", json={"name": "First folder"}
                    ).json()
                    second_collection = client.post(
                        "/api/collections", json={"name": "Second folder"}
                    ).json()

                    shared_response = client.post(
                        "/api/clips",
                        json={
                            "title": "Shared & selected",
                            "url": "https://example.test/shared?a=1&b=2",
                            "source_type": "link",
                            "collection_id": first_collection["id"],
                        },
                    )
                    self.assertEqual(shared_response.status_code, 201)
                    shared_clip_id = shared_response.json()["id"]
                    membership_response = client.put(
                        f"/api/collections/{second_collection['id']}/clips/"
                        f"{shared_clip_id}"
                    )
                    self.assertEqual(membership_response.status_code, 200)

                    unclassified_response = client.post(
                        "/api/clips",
                        json={
                            "title": "Unclassified selected",
                            "url": "https://example.test/unclassified",
                            "source_type": "link",
                        },
                    )
                    self.assertEqual(unclassified_response.status_code, 201)
                    unclassified_clip_id = unclassified_response.json()["id"]

                    unselected_response = client.post(
                        "/api/clips",
                        json={
                            "title": "Unselected clip",
                            "url": "https://example.test/unselected",
                            "source_type": "link",
                            "collection_id": first_collection["id"],
                        },
                    )
                    self.assertEqual(unselected_response.status_code, 201)

                    response = client.get(
                        "/api/bookmarks.html",
                        params=[
                            ("clip_ids", str(shared_clip_id)),
                            ("clip_ids", str(unclassified_clip_id)),
                            ("clip_ids", str(shared_clip_id)),
                        ],
                    )

                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.headers["x-clipnest-invalid-url-count"], "0")
                parser = BookmarkHTMLParser()
                parser.feed(response.text)
                self.assertEqual(
                    parser.folders,
                    [
                        (
                            "First folder",
                            [
                                (
                                    "https://example.test/shared?a=1&b=2",
                                    "Shared & selected",
                                )
                            ],
                        ),
                        (
                            "Second folder",
                            [
                                (
                                    "https://example.test/shared?a=1&b=2",
                                    "Shared & selected",
                                )
                            ],
                        ),
                        (
                            "未分类",
                            [
                                (
                                    "https://example.test/unclassified",
                                    "Unclassified selected",
                                )
                            ],
                        ),
                    ],
                )
                self.assertNotIn("Unselected clip", response.text)
                self.assertNotIn("https://example.test/unselected", response.text)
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
