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
            url="HTTPS://Example.test/Case?Q=One#first",
            title="第一条",
            content="完整正文",
            notes="保留的备注",
            tags=["保留标签"],
            collection_id=self.collection["id"],
        )
        self.second_duplicate = self.store.create_clip(
            url="https://example.TEST/Case?Q=One#second",
            title="第二条",
        )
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

    def test_groups_only_fragment_and_scheme_or_host_case_variants(self) -> None:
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


if __name__ == "__main__":
    unittest.main()
