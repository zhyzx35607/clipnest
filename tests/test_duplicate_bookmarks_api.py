"""Duplicate bookmark listing endpoint checks."""

from __future__ import annotations

import sqlite3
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

    def test_confirms_duplicate_merge_and_keeps_union_of_tags(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            app = create_app(Path(directory) / "clipnest.sqlite3")
            try:
                with TestClient(app) as client:
                    duplicate_url = "https://example.test/merge"
                    first_response = client.post(
                        "/api/clips",
                        json={
                            "url": duplicate_url,
                            "title": "第一条",
                            "notes": "第一条备注",
                            "tags": ["共享标签", "来源标签甲"],
                        },
                    )
                    second_response = client.post(
                        "/api/clips",
                        json={
                            "url": duplicate_url,
                            "title": "第二条",
                            "notes": "第二条备注",
                            "tags": ["共享标签", "来源标签乙"],
                        },
                    )
                    unique_response = client.post(
                        "/api/clips",
                        json={
                            "url": "https://example.test/unique",
                            "title": "不重复的收藏",
                            "notes": "唯一备注",
                            "tags": ["唯一标签"],
                        },
                    )
                    self.assertEqual(first_response.status_code, 201)
                    self.assertEqual(second_response.status_code, 201)
                    self.assertEqual(unique_response.status_code, 201)
                    first = first_response.json()
                    second = second_response.json()
                    unique = unique_response.json()

                    response = client.post(
                        "/api/clips/duplicates/merge",
                        json={
                            "url": duplicate_url,
                            "keep_id": second["id"],
                            "clip_ids": [first["id"], second["id"]],
                            "title": "合并后的标题",
                            "notes": "合并后的备注",
                        },
                    )
                    self.assertEqual(response.status_code, 200, response.text)
                    result = response.json()
                    self.assertEqual(result["clip"]["id"], second["id"])
                    self.assertEqual(result["clip"]["url"], duplicate_url)
                    self.assertEqual(result["clip"]["title"], "合并后的标题")
                    self.assertEqual(result["clip"]["notes"], "合并后的备注")
                    self.assertEqual(
                        set(result["clip"]["tags"]),
                        {"共享标签", "来源标签甲", "来源标签乙"},
                    )
                    self.assertIn(first["id"], result["merged_ids"])

                    remaining = {
                        clip["id"]: clip
                        for clip in app.state.collection_store.list_clips()
                    }
                    self.assertEqual(set(remaining), {second["id"], unique["id"]})
                    self.assertEqual(remaining[unique["id"]], unique)
                    duplicates_response = client.get("/api/clips/duplicates")
                    self.assertEqual(duplicates_response.status_code, 200)
                    self.assertEqual(duplicates_response.json(), {"groups": [], "duplicate_count": 0})
            finally:
                store = getattr(app.state, "collection_store", None)
                if store is not None:
                    store.close()

    def test_rejects_stale_incomplete_merge_without_database_changes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "clipnest.sqlite3"
            app = create_app(database)
            try:
                with TestClient(app) as client:
                    duplicate_url = "https://example.test/stale-merge"
                    created = [
                        client.post(
                            "/api/clips",
                            json={"url": duplicate_url, "title": title},
                        ).json()
                        for title in ("第一条", "第二条", "第三条")
                    ]
                    store = app.state.collection_store
                    with sqlite3.connect(database) as connection:
                        before = list(connection.iterdump())

                    response = client.post(
                        "/api/clips/duplicates/merge",
                        json={
                            "url": duplicate_url,
                            "keep_id": created[0]["id"],
                            "clip_ids": [created[0]["id"], created[1]["id"]],
                            "title": "不应保存",
                            "notes": "不应保存",
                        },
                    )
                    self.assertIn(response.status_code, {400, 409, 422}, response.text)

                    with sqlite3.connect(database) as connection:
                        self.assertEqual(list(connection.iterdump()), before)
                    self.assertEqual(len(store.list_duplicate_groups()), 1)
                    self.assertEqual(store.list_duplicate_groups()[0]["count"], 3)
            finally:
                store = getattr(app.state, "collection_store", None)
                if store is not None:
                    store.close()
