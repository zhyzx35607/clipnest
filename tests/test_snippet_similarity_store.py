from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from clipnest.collections import CollectionStore


class SnippetSimilarityStoreTests(unittest.TestCase):
    BASE_CONTENT = (
        "Deployment checklist:\n"
        "- Verify the database backup completed.\n"
        "- Run migrations in staging first.\n"
        "- Confirm health checks before rollout."
    )

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.database = Path(directory.name) / "clipnest.sqlite3"
        self.store = CollectionStore(self.database)
        self.addCleanup(self.store.close)

    def test_exact_matches_normalize_line_endings_and_return_metadata(self) -> None:
        clip = self.store.create_clip(
            url="https://example.test/deployment-checklist",
            title="Deployment checklist",
            tags=["release", "operations"],
            content=self.BASE_CONTENT,
            source_type="text",
        )

        results = self.store.find_similar_clips(
            f"\r\n{self.BASE_CONTENT.replace(chr(10), chr(13) + chr(10))}\r\n"
        )

        self.assertEqual([item["id"] for item in results], [clip["id"]])
        self.assertEqual(results[0]["match_type"], "exact")
        self.assertEqual(results[0]["similarity"], 1.0)
        self.assertEqual(results[0]["matched_length"], len(self.BASE_CONTENT))
        self.assertEqual(results[0]["title"], "Deployment checklist")
        self.assertEqual(results[0]["tags"], ["operations", "release"])
        self.assertEqual(results[0]["url"], "https://example.test/deployment-checklist")

    def test_minor_edit_and_additional_explanation_are_meaningful_matches(self) -> None:
        clip = self.store.create_clip(
            title="Expanded deployment checklist",
            content=(
                self.BASE_CONTENT
                + "\n- Record the release identifier for the audit log."
            ),
            source_type="code",
        )

        results = self.store.find_similar_clips(self.BASE_CONTENT)

        self.assertEqual([item["id"] for item in results], [clip["id"]])
        self.assertEqual(results[0]["match_type"], "similar")
        self.assertGreaterEqual(results[0]["similarity"], 0.72)
        self.assertLess(results[0]["similarity"], 1.0)
        self.assertGreaterEqual(results[0]["matched_length"], len(self.BASE_CONTENT) * 0.45)

    def test_short_or_common_word_overlap_does_not_create_false_positive(self) -> None:
        short_clip = self.store.create_clip(
            title="Short overlap",
            content="the quick brown fox",
            source_type="text",
        )
        common_words_clip = self.store.create_clip(
            title="Common words",
            content="the the the the the the the the the the the the",
            source_type="text",
        )

        results = self.store.find_similar_clips(
            "the quick brown fox jumps over the lazy dog and waits quietly"
        )

        self.assertNotIn(short_clip["id"], [item["id"] for item in results])
        self.assertNotIn(common_words_clip["id"], [item["id"] for item in results])

    def test_exclude_clip_id_omits_the_requested_clip(self) -> None:
        first = self.store.create_clip(
            title="First copy", content=self.BASE_CONTENT, source_type="text"
        )
        second = self.store.create_clip(
            title="Second copy", content=self.BASE_CONTENT, source_type="text"
        )

        results = self.store.find_similar_clips(
            self.BASE_CONTENT, exclude_clip_id=str(first["id"])
        )

        self.assertEqual([item["id"] for item in results], [second["id"]])

    def test_only_text_and_code_sources_are_considered(self) -> None:
        text_clip = self.store.create_clip(
            title="Text body", content=self.BASE_CONTENT, source_type="text"
        )
        code_clip = self.store.create_clip(
            title="Code body", content=self.BASE_CONTENT, source_type="code"
        )
        web_clip = self.store.create_clip(
            url="https://example.test/web-body",
            title="Web body",
            content=self.BASE_CONTENT,
            source_type="web",
        )
        link_clip = self.store.create_clip(
            url="https://example.test/link-body",
            title="Link body",
            content=self.BASE_CONTENT,
            source_type="link",
        )
        image_clip = self.store.create_image_clip(
            title="Image body",
            image_data=b"image bytes",
            mime_type="image/png",
            filename="body.png",
        )

        legacy_code_clip = self.store.create_clip(
            title="Legacy code body", content=self.BASE_CONTENT, source_type="code"
        )
        with self.store._connection:
            self.store._connection.execute(
                "UPDATE clips SET source_type = 'code_snippet' WHERE id = ?",
                (legacy_code_clip["id"],),
            )

        result_ids = [item["id"] for item in self.store.find_similar_clips(self.BASE_CONTENT)]

        self.assertEqual(
            set(result_ids),
            {text_clip["id"], code_clip["id"], legacy_code_clip["id"]},
        )
        self.assertNotIn(web_clip["id"], result_ids)
        self.assertNotIn(link_clip["id"], result_ids)
        self.assertNotIn(image_clip["id"], result_ids)

    def test_exact_matches_are_first_and_same_scores_are_newest_first(self) -> None:
        oldest = self.store.create_clip(
            title="Oldest copy", content=self.BASE_CONTENT, source_type="text"
        )
        similar = self.store.create_clip(
            title="Similar copy",
            content=self.BASE_CONTENT + "\n- Add a post-release review note.",
            source_type="text",
        )
        newest = self.store.create_clip(
            title="Newest copy", content=self.BASE_CONTENT, source_type="text"
        )

        first_results = self.store.find_similar_clips(self.BASE_CONTENT)
        second_results = self.store.find_similar_clips(self.BASE_CONTENT)

        self.assertEqual(
            [item["id"] for item in first_results],
            [newest["id"], oldest["id"], similar["id"]],
        )
        self.assertEqual(first_results, second_results)
        self.assertEqual(first_results[0]["match_type"], "exact")
        self.assertEqual(first_results[1]["match_type"], "exact")
        self.assertEqual(first_results[2]["match_type"], "similar")

    def test_updated_content_is_used_by_later_searches(self) -> None:
        clip = self.store.create_clip(
            title="Mutable body", content=self.BASE_CONTENT, source_type="text"
        )
        updated_content = (
            "Incident response runbook:\n"
            "- Page the service owner when an alert fires.\n"
            "- Record the timeline and affected components.\n"
            "- Verify recovery before closing the incident."
        )

        self.store.update_clip(clip["id"], content=updated_content)

        self.assertEqual(self.store.find_similar_clips(self.BASE_CONTENT), [])
        updated_results = self.store.find_similar_clips(updated_content)
        self.assertEqual([item["id"] for item in updated_results], [clip["id"]])
        self.assertEqual(updated_results[0]["match_type"], "exact")

    def test_blank_and_invalid_queries_are_rejected_or_empty(self) -> None:
        self.store.create_clip(
            title="Stored body", content=self.BASE_CONTENT, source_type="text"
        )

        for query in ("", " \t\r\n"):
            with self.subTest(query=repr(query)):
                self.assertEqual(self.store.find_similar_clips(query), [])

        for query in (None, 123):
            with self.subTest(query=repr(query)):
                with self.assertRaises(ValueError):
                    self.store.find_similar_clips(query)  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
