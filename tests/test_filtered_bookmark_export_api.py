"""Filtered bookmark HTML export uses the complete clip-list filter set."""

from __future__ import annotations

import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote

from fastapi.testclient import TestClient

from clipnest.app import create_app


class _BookmarkHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.folders: list[tuple[str, list[tuple[str, str]]]] = []
        self._folder_title: str | None = None
        self._current_folder: tuple[str, list[tuple[str, str]]] | None = None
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


class FilteredBookmarkExportAPITests(unittest.TestCase):
    def test_export_matches_full_filtered_clip_list_without_mutating_data(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            app = create_app(Path(directory) / "clipnest.sqlite3")
            try:
                with TestClient(app) as client:
                    collection_response = client.post(
                        "/api/collections", json={"name": "研究 & 阅读"}
                    )
                    self.assertEqual(
                        collection_response.status_code,
                        201,
                        collection_response.text,
                    )
                    collection_id = collection_response.json()["id"]
                    other_collection_response = client.post(
                        "/api/collections", json={"name": "其他收藏"}
                    )
                    self.assertEqual(
                        other_collection_response.status_code,
                        201,
                        other_collection_response.text,
                    )

                    fixtures = (
                        {
                            "key": "special",
                            "title": "研究 <猫 & ‘书签’>",
                            "url": "https://research.example.test/中文/猫?topic=书签&part=1",
                            "tags": ["精读", "计划"],
                            "collection_id": collection_id,
                        },
                        {
                            "key": "second",
                            "title": "研究路线：第二条",
                            "url": "https://research.example.test/研究/第二条",
                            "tags": ["精读", "计划"],
                            "collection_id": collection_id,
                        },
                        {
                            "key": "invalid",
                            "title": "研究中的无效链接",
                            "content": "这条剪藏没有网页链接",
                            "tags": ["精读", "计划"],
                            "collection_id": collection_id,
                            "source_type": "text",
                        },
                        {
                            "key": "wrong_query",
                            "title": "Unrelated reference",
                            "url": "https://research.example.test/reference",
                            "tags": ["精读", "计划"],
                            "collection_id": collection_id,
                        },
                        {
                            "key": "wrong_tag",
                            "title": "研究但标签不同",
                            "url": "https://research.example.test/other-tag",
                            "tags": ["临时", "计划"],
                            "collection_id": collection_id,
                        },
                        {
                            "key": "wrong_collection",
                            "title": "研究但收藏集不同",
                            "url": "https://research.example.test/other-folder",
                            "tags": ["精读", "计划"],
                            "collection_id": other_collection_response.json()["id"],
                        },
                    )
                    created_by_key = {}
                    for fixture in fixtures:
                        clip_response = client.post(
                            "/api/clips",
                            json={
                                "title": fixture["title"],
                                "url": fixture.get("url"),
                                "content": fixture.get("content"),
                                "source_type": fixture.get("source_type", "web"),
                                "tags": fixture["tags"],
                                "collection_id": fixture["collection_id"],
                            },
                        )
                        self.assertEqual(
                            clip_response.status_code, 201, clip_response.text
                        )
                        created_by_key[fixture["key"]] = clip_response.json()

                    filters = [
                        ("collection", str(collection_id)),
                        ("tags", "精读"),
                        ("tags", "计划"),
                        ("q", "研究"),
                    ]
                    expected_response = client.get("/api/clips", params=filters)
                    self.assertEqual(
                        expected_response.status_code,
                        200,
                        expected_response.text,
                    )
                    expected_clips = expected_response.json()
                    self.assertEqual(
                        [clip["id"] for clip in expected_clips],
                        [
                            created_by_key["special"]["id"],
                            created_by_key["second"]["id"],
                            created_by_key["invalid"]["id"],
                        ],
                    )

                    before_clips = client.get("/api/clips")
                    before_collections = client.get("/api/collections")
                    self.assertEqual(before_clips.status_code, 200, before_clips.text)
                    self.assertEqual(
                        before_collections.status_code,
                        200,
                        before_collections.text,
                    )

                    export_response = client.get(
                        "/api/clips/bookmarks.html", params=filters
                    )

                    after_clips = client.get("/api/clips")
                    after_collections = client.get("/api/collections")

                self.assertEqual(export_response.status_code, 200, export_response.text)
                self.assertEqual(
                    export_response.headers["content-type"],
                    "text/html; charset=utf-8",
                )
                self.assertEqual(
                    export_response.headers["content-disposition"],
                    "attachment; filename*=UTF-8''"
                    f"{quote('当前筛选结果.html', safe='')}",
                )
                self.assertEqual(
                    export_response.headers["x-clipnest-invalid-url-count"], "1"
                )
                parser = _BookmarkHTMLParser()
                parser.feed(export_response.text)
                self.assertEqual(
                    parser.folders,
                    [
                        (
                            "研究 & 阅读",
                            [
                                (clip["url"], clip["title"])
                                for clip in expected_clips
                                if clip["id"] != created_by_key["invalid"]["id"]
                            ],
                        )
                    ],
                )
                self.assertNotIn("Unrelated reference", export_response.text)
                self.assertNotIn("研究中的无效链接", export_response.text)
                self.assertNotIn("其他收藏", export_response.text)
                self.assertEqual(after_clips.status_code, 200, after_clips.text)
                self.assertEqual(
                    after_collections.status_code, 200, after_collections.text
                )
                self.assertEqual(after_clips.json(), before_clips.json())
                self.assertEqual(after_collections.json(), before_collections.json())
            finally:
                store = getattr(app.state, "collection_store", None)
                if store is not None:
                    store.close()

    def test_export_counts_invalid_multi_collection_entries_not_unique_clips(
        self,
    ) -> None:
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
                    valid_clip = client.post(
                        "/api/clips",
                        json={
                            "title": "Valid result",
                            "url": "https://example.test/valid",
                            "collection_id": first_collection["id"],
                            "tags": ["filtered"],
                        },
                    )
                    invalid_clip = client.post(
                        "/api/clips",
                        json={
                            "title": "Invalid result",
                            "content": "No bookmark URL",
                            "source_type": "text",
                            "collection_id": first_collection["id"],
                            "tags": ["filtered"],
                        },
                    )
                    self.assertEqual(valid_clip.status_code, 201, valid_clip.text)
                    self.assertEqual(invalid_clip.status_code, 201, invalid_clip.text)
                    membership_response = client.put(
                        f"/api/collections/{second_collection['id']}/clips/"
                        f"{invalid_clip.json()['id']}"
                    )
                    self.assertEqual(
                        membership_response.status_code,
                        200,
                        membership_response.text,
                    )

                    filters = [("tags", "filtered")]
                    filtered_response = client.get("/api/clips", params=filters)
                    export_response = client.get(
                        "/api/clips/bookmarks.html", params=filters
                    )

                self.assertEqual(filtered_response.status_code, 200)
                self.assertEqual(len(filtered_response.json()), 2)
                self.assertEqual(export_response.status_code, 200, export_response.text)
                self.assertEqual(
                    export_response.headers["x-clipnest-invalid-url-count"], "2"
                )
                parser = _BookmarkHTMLParser()
                parser.feed(export_response.text)
                self.assertEqual(
                    parser.folders,
                    [
                        (
                            "First folder",
                            [("https://example.test/valid", "Valid result")],
                        )
                    ],
                )
            finally:
                store = getattr(app.state, "collection_store", None)
                if store is not None:
                    store.close()

    def test_export_returns_422_when_filtered_results_have_no_valid_url(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            app = create_app(Path(directory) / "clipnest.sqlite3")
            try:
                with TestClient(app) as client:
                    collection = client.post(
                        "/api/collections", json={"name": "Text notes"}
                    ).json()
                    clip_response = client.post(
                        "/api/clips",
                        json={
                            "title": "Filtered text note",
                            "content": "No web URL",
                            "source_type": "text",
                            "tags": ["filtered"],
                            "collection_id": collection["id"],
                        },
                    )
                    self.assertEqual(clip_response.status_code, 201, clip_response.text)
                    filtered_response = client.get(
                        "/api/clips",
                        params=[
                            ("collection", str(collection["id"])),
                            ("tags", "filtered"),
                        ],
                    )
                    export_response = client.get(
                        "/api/clips/bookmarks.html",
                        params=[
                            ("collection", str(collection["id"])),
                            ("tags", "filtered"),
                        ],
                    )

                self.assertEqual(filtered_response.status_code, 200)
                self.assertEqual(len(filtered_response.json()), 1)
                self.assertEqual(export_response.status_code, 422)
                self.assertIn("没有可导出的有效网页链接", export_response.json()["detail"])
            finally:
                store = getattr(app.state, "collection_store", None)
                if store is not None:
                    store.close()

    def test_export_groups_cross_collection_results_and_counts_missing_urls(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            app = create_app(Path(directory) / "clipnest.sqlite3")
            try:
                with TestClient(app) as client:
                    first_collection = client.post(
                        "/api/collections", json={"name": "第一收藏"}
                    ).json()
                    second_collection = client.post(
                        "/api/collections", json={"name": "第二收藏"}
                    ).json()

                    shared_response = client.post(
                        "/api/clips",
                        json={
                            "title": "跨集链接",
                            "url": "https://example.test/shared",
                            "tags": ["跨集"],
                            "collection_id": first_collection["id"],
                        },
                    )
                    self.assertEqual(shared_response.status_code, 201)
                    shared_clip = shared_response.json()
                    membership_response = client.put(
                        f"/api/collections/{second_collection['id']}/clips/"
                        f"{shared_clip['id']}"
                    )
                    self.assertEqual(
                        membership_response.status_code,
                        200,
                        membership_response.text,
                    )

                    invalid_response = client.post(
                        "/api/clips",
                        json={
                            "title": "跨集文字剪藏",
                            "content": "没有可导出的网页链接",
                            "source_type": "text",
                            "tags": ["跨集"],
                            "collection_id": first_collection["id"],
                        },
                    )
                    self.assertEqual(
                        invalid_response.status_code, 201, invalid_response.text
                    )
                    second_response = client.post(
                        "/api/clips",
                        json={
                            "title": "第二个跨集链接",
                            "url": "https://example.test/second",
                            "tags": ["跨集"],
                            "collection_id": second_collection["id"],
                        },
                    )
                    self.assertEqual(second_response.status_code, 201)

                    filters = [("tags", "跨集")]
                    expected_response = client.get("/api/clips", params=filters)
                    self.assertEqual(
                        expected_response.status_code,
                        200,
                        expected_response.text,
                    )
                    expected_clips = expected_response.json()
                    self.assertEqual(
                        {clip["id"] for clip in expected_clips},
                        {
                            shared_clip["id"],
                            invalid_response.json()["id"],
                            second_response.json()["id"],
                        },
                    )

                    export_response = client.get(
                        "/api/clips/bookmarks.html", params=filters
                    )

                self.assertEqual(export_response.status_code, 200, export_response.text)
                self.assertEqual(
                    export_response.headers["x-clipnest-invalid-url-count"], "1"
                )
                parser = _BookmarkHTMLParser()
                parser.feed(export_response.text)

                expected_folders = {
                    "第一收藏": [],
                    "第二收藏": [],
                }
                for clip in expected_clips:
                    if clip["url"]:
                        bookmark = (clip["url"], clip["title"])
                        if first_collection["id"] in clip["collection_ids"]:
                            expected_folders["第一收藏"].append(bookmark)
                        if second_collection["id"] in clip["collection_ids"]:
                            expected_folders["第二收藏"].append(bookmark)

                self.assertEqual(dict(parser.folders), expected_folders)
                self.assertNotIn("跨集文字剪藏", export_response.text)
            finally:
                store = getattr(app.state, "collection_store", None)
                if store is not None:
                    store.close()


if __name__ == "__main__":
    unittest.main()
