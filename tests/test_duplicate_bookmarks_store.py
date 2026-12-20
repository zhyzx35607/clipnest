from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from clipnest.collections import CollectionStore


class DuplicateBookmarksStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.database = Path(directory.name) / "clipnest.sqlite3"
        self.store = CollectionStore(self.database)
        self.addCleanup(self.store.close)
        self.collection = self.store.create_collection("重复链接测试")

        self.first_duplicate = self.store.create_clip(
            url="https://example.test/Case?Q=One",
            title="第一条",
            content="完整正文",
            notes="保留的备注",
            tags=["保留标签"],
            collection_id=self.collection["id"],
        )
        self.second_duplicate = self.store.create_clip(
            url="https://example.test/Case?Q=One",
            title="第二条",
        )
        self.store.create_clip(url="https://example.test/Case?Q=One#fragment")
        self.store.create_clip(url="HTTPS://example.test/Case?Q=One")
        self.store.create_clip(url="https://EXAMPLE.test/Case?Q=One")
        self.store.create_clip(url="https://example.test/case?Q=One")
        self.store.create_clip(url="https://example.test/Case?q=One")
        self.store.create_clip(url="https://example.test/Case?Q=Two")
        self.store.create_clip(url="http://example.test/Case?Q=One")
        self.store.create_clip(
            source_type="text",
            content="没有 URL 的文字收藏",
        )
        self.store.create_image_clip(
            title="没有 URL 的图片收藏",
            image_data=b"image bytes",
            mime_type="image/png",
            filename="saved.png",
        )

    def test_groups_only_clips_with_identical_stored_urls(self) -> None:
        groups = self.store.list_duplicate_groups()

        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["url"], "https://example.test/Case?Q=One")
        self.assertEqual(groups[0]["count"], 2)
        self.assertEqual(
            {clip["id"] for clip in groups[0]["clips"]},
            {self.first_duplicate["id"], self.second_duplicate["id"]},
        )

    def test_duplicate_results_include_complete_clip_details(self) -> None:
        group = self.store.list_duplicate_groups()[0]
        all_clips = {clip["id"]: clip for clip in self.store.list_clips()}

        self.assertEqual(
            {clip["id"]: clip for clip in group["clips"]},
            {
                self.first_duplicate["id"]: all_clips[self.first_duplicate["id"]],
                self.second_duplicate["id"]: all_clips[self.second_duplicate["id"]],
            },
        )
        first = next(
            clip
            for clip in group["clips"]
            if clip["id"] == self.first_duplicate["id"]
        )
        self.assertEqual(first["content"], "完整正文")
        self.assertEqual(first["notes"], "保留的备注")
        self.assertEqual(first["tags"], ["保留标签"])
        self.assertEqual(first["collection_ids"], [self.collection["id"]])

    def test_listing_duplicate_groups_does_not_change_saved_data(self) -> None:
        with sqlite3.connect(self.database) as connection:
            before = list(connection.iterdump())

        self.store.list_duplicate_groups()

        with sqlite3.connect(self.database) as connection:
            self.assertEqual(list(connection.iterdump()), before)

    def test_merge_rejects_urls_that_are_not_exact_matches_without_changes(self) -> None:
        near_match = next(
            clip
            for clip in self.store.list_clips()
            if clip["url"] == "https://example.test/Case?Q=One#fragment"
        )
        with sqlite3.connect(self.database) as connection:
            before = list(connection.iterdump())

        with self.assertRaisesRegex(ValueError, "分组已变化"):
            self.store.merge_duplicate_clips(
                "https://example.test/Case?Q=One",
                self.first_duplicate["id"],
                [self.first_duplicate["id"], near_match["id"]],
                "不应写入",
                "不应写入",
            )

        with sqlite3.connect(self.database) as connection:
            self.assertEqual(list(connection.iterdump()), before)

    def test_merge_rejects_distinct_nonempty_bodies_without_changes(self) -> None:
        with sqlite3.connect(self.database) as connection:
            before = list(connection.iterdump())

        with self.assertRaisesRegex(ValueError, "不同的正文"):
            self.store.merge_duplicate_clips(
                "https://example.test/Case?Q=One",
                self.second_duplicate["id"],
                [self.first_duplicate["id"], self.second_duplicate["id"]],
                "不应写入",
                "不应写入",
            )

        with sqlite3.connect(self.database) as connection:
            self.assertEqual(list(connection.iterdump()), before)

    def test_merge_rejects_related_data_on_deleted_clip_without_changes(self) -> None:
        related_url = "https://example.test/related-merge"
        keeper = self.store.create_clip(
            url=related_url,
            title="保留条目",
            content="相同正文",
            notes="保留备注",
        )
        related = self.store.create_clip(
            url=related_url,
            title="关联条目",
            content="相同正文",
            notes="来源备注",
            collection_id=self.collection["id"],
        )
        with sqlite3.connect(self.database) as connection:
            before = list(connection.iterdump())

        with self.assertRaisesRegex(ValueError, "收藏集"):
            self.store.merge_duplicate_clips(
                related_url,
                keeper["id"],
                [keeper["id"], related["id"]],
                "不应写入",
                "不应写入",
            )

        with sqlite3.connect(self.database) as connection:
            self.assertEqual(list(connection.iterdump()), before)


if __name__ == "__main__":
    unittest.main()
