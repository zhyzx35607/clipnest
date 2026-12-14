"""SQLite search and collection filters preserve saved clips and their order."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from clipnest.collections import CollectionStore


class SearchFilterStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.database = Path(directory.name) / "clipnest.sqlite3"
        self.store = CollectionStore(self.database)
        self.addCleanup(lambda: self.store.close())
        self.research = self.store.create_collection("研究资料")
        self.planning = self.store.create_collection("计划参考")
        self.empty_collection = self.store.create_collection("空收藏集")
        self.title_clip = self.store.create_clip(
            url="https://example.test/title-source",
            title="SQLite handbook",
            notes="A saved guide.",
            content="A unique saved body.",
            tags=["saved-research"],
            send_to_inbox=True,
            collection_id=self.research["id"],
        )
        self.url_clip = self.store.create_clip(
            url="https://example.test/sqlite-guide",
            title="Index guide",
            notes="Keep for later.",
            collection_id=self.research["id"],
        )
        self.notes_clip = self.store.create_clip(
            url="https://another.test/query",
            title="Query tuning",
            notes="Review SQLite performance.",
            collection_id=self.planning["id"],
        )
        self.other_clip = self.store.create_clip(
            url="https://example.test/travel",
            title="Travel plans",
            notes="Book tickets.",
            collection_id=self.research["id"],
        )
        self.unfiled_clip = self.store.create_clip(
            url="https://unfiled.test/reading",
            title="Reading list",
        )
        self.store.add_clip(self.planning["id"], self.title_clip["id"])

    def test_keywords_match_title_url_and_notes(self) -> None:
        for query, clip, source in (
            ("handbook", self.title_clip, "title"),
            ("/sqlite-guide", self.url_clip, "url"),
            ("Review SQLite performance", self.notes_clip, "notes"),
        ):
            with self.subTest(query=query):
                results = self.store.list_clips(query=query)
                self.assertEqual([item["id"] for item in results], [clip["id"]])
                self.assertEqual(results[0]["match_sources"], [source])

        results = self.store.list_clips(query=" \tSQLiTe\n")
        self.assertEqual(
            [item["id"] for item in results],
            [self.notes_clip["id"], self.url_clip["id"], self.title_clip["id"]],
        )
        self.assertTrue(all(item["match_phrase"] == "SQLiTe" for item in results))

    def test_collection_filter_uses_membership_and_saved_reading_order(self) -> None:
        research = self.store.list_clips(collection_id=str(self.research["id"]))
        planning = self.store.list_clips(collection_id=self.planning["id"])

        self.assertEqual(
            [item["id"] for item in research],
            [self.title_clip["id"], self.url_clip["id"], self.other_clip["id"]],
        )
        self.assertEqual(
            [item["id"] for item in planning],
            [self.notes_clip["id"], self.title_clip["id"]],
        )
        self.assertEqual(
            self.store.list_clips(collection_id=self.empty_collection["id"]), []
        )

    def test_keyword_and_collection_filters_return_their_intersection(self) -> None:
        for collection, expected in (
            (self.research, [self.title_clip["id"], self.url_clip["id"]]),
            (self.planning, [self.notes_clip["id"], self.title_clip["id"]]),
            (self.empty_collection, []),
        ):
            with self.subTest(collection=collection["name"]):
                results = self.store.list_clips(
                    collection_id=collection["id"], query="sqlite"
                )
                self.assertEqual([item["id"] for item in results], expected)

        self.assertEqual(
            self.store.list_clips(
                collection_id=self.research["id"], query="Review SQLite performance"
            ),
            [],
        )

    def test_existing_body_tag_and_source_search_remains_available(self) -> None:
        for query, clip, source in (
            ("unique saved body", self.title_clip, "content"),
            ("saved-research", self.title_clip, "tags"),
            ("another.test", self.notes_clip, "source_domain"),
        ):
            with self.subTest(query=query):
                results = self.store.list_clips(query=query)
                self.assertEqual([item["id"] for item in results], [clip["id"]])
                self.assertIn(source, results[0]["match_sources"])

        results = self.store.list_clips(
            collection_id=self.research["id"],
            query="sqlite",
            tag="SAVED-RESEARCH",
            source="EXAMPLE.TEST",
        )
        self.assertEqual([item["id"] for item in results], [self.title_clip["id"]])

    def test_no_match_and_cleared_filters_restore_the_full_list(self) -> None:
        all_clips = self.store.list_clips()
        research_clips = self.store.list_clips(collection_id=self.research["id"])
        self.assertEqual(self.store.list_clips(query="不存在的搜索词"), [])
        self.assertEqual(
            self.store.list_clips(
                collection_id=self.research["id"], query="不存在的搜索词"
            ),
            [],
        )

        for query in (None, "", " \t\n"):
            with self.subTest(query=query):
                self.assertEqual(self.store.list_clips(query=query), all_clips)
                self.assertEqual(
                    self.store.list_clips(collection_id=self.research["id"], query=query),
                    research_clips,
                )

        self.assertEqual(len(all_clips), 5)
        self.assertIn(self.unfiled_clip["id"], [item["id"] for item in all_clips])

    def test_keyword_like_metacharacters_are_literal(self) -> None:
        literal = self.store.create_clip(
            url="https://example.test/literal",
            title="Literal characters",
            notes="Code 100%_complete\\path",
            collection_id=self.research["id"],
        )
        self.store.create_clip(
            url="https://example.test/decoy",
            title="Similar characters",
            notes="Code 100xxcomplete\\path",
            collection_id=self.research["id"],
        )
        results = self.store.list_clips(
            collection_id=self.research["id"], query="100%_complete\\path"
        )
        self.assertEqual([item["id"] for item in results], [literal["id"]])

    def test_search_does_not_change_any_saved_data(self) -> None:
        with sqlite3.connect(self.database) as connection:
            before = list(connection.iterdump())

        for query in ("sqlite", "missing", "' OR 1 = 1 --", "", None):
            self.store.list_clips(query=query)
            self.store.list_clips(collection_id=self.research["id"], query=query)
            self.store.list_clips(collection_id=self.planning["id"], query=query)

        with sqlite3.connect(self.database) as connection:
            self.assertEqual(list(connection.iterdump()), before)

    def test_search_and_collection_filters_work_after_reopening_database(self) -> None:
        self.store.close()
        self.store = CollectionStore(self.database)

        results = self.store.list_clips(
            collection_id=self.planning["id"], query="sqlite"
        )
        self.assertEqual(
            [item["id"] for item in results],
            [self.notes_clip["id"], self.title_clip["id"]],
        )
        self.assertEqual(results[0]["notes"], "Review SQLite performance.")
        self.assertEqual(len(self.store.list_clips()), 5)


if __name__ == "__main__":
    unittest.main()
