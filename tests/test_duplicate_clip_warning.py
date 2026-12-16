from __future__ import annotations

import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from fastapi.testclient import TestClient

from clipnest.app import create_app
from clipnest.duplicate_warning import find_similar_clips


@contextmanager
def _client() -> Iterator[TestClient]:
    with tempfile.TemporaryDirectory() as directory:
        app = create_app(Path(directory) / "clipnest.sqlite3")
        try:
            with TestClient(app) as client:
                yield client
        finally:
            store = getattr(app.state, "collection_store", None)
            if store is not None:
                store.close()


class DuplicateClipWarningTests(unittest.TestCase):
    def test_returns_highly_similar_candidates_before_unrelated_clips(self) -> None:
        target = {
            "id": 1,
            "title": "Practical guide to SQLite query optimization",
            "content": (
                "SQLite query plans help explain how a database executes a statement. "
                "Use indexes to reduce full table scans and keep frequently queried "
                "data fast. Review the plan after changing the schema."
            ),
            "url": "https://docs.example.test/sqlite/query-optimization",
            "notes": "",
        }
        close_match = {
            "id": 2,
            "title": "Practical guide to SQLite query tuning",
            "content": (
                "SQLite query plans help explain how a database executes a statement. "
                "Use indexes to reduce full table scans and keep frequently queried "
                "data fast. Review the plan after changing the schema and indexes."
            ),
            "url": "https://docs.example.test/sqlite/query-tuning",
            "notes": "",
        }
        unrelated = {
            "id": 3,
            "title": "A guide to planting tomatoes in spring",
            "content": "Prepare the garden soil and give tomato seedlings plenty of sunlight.",
            "url": "https://gardening.example.test/tomatoes",
            "notes": "",
        }

        matches = find_similar_clips(target, [unrelated, close_match])

        self.assertEqual([item["id"] for item in matches], [2])
        self.assertGreaterEqual(matches[0]["similarity"], 0.76)
        self.assertIn("content", matches[0]["match_sources"])

    def test_does_not_match_on_short_common_text(self) -> None:
        target = {"id": 1, "title": "How to save", "content": "", "notes": ""}
        candidate = {"id": 2, "title": "How to save", "content": "", "notes": ""}

        self.assertEqual(find_similar_clips(target, [candidate]), [])

    def test_empty_fields_produce_no_candidates(self) -> None:
        target = {"id": 1, "title": "", "content": "", "url": "", "notes": ""}
        candidate = {"id": 2, "title": "", "content": "", "url": "", "notes": ""}

        self.assertEqual(find_similar_clips(target, [candidate]), [])

    def test_similar_urls_without_similar_text_do_not_match(self) -> None:
        target = {
            "id": 1,
            "title": "Archive state 0",
            "content": "",
            "url": "https://example.test/archive-state-0",
            "notes": "",
        }
        candidate = {
            "id": 2,
            "title": "Archive state 1",
            "content": "",
            "url": "https://example.test/archive-state-1",
            "notes": "",
        }

        self.assertEqual(find_similar_clips(target, [candidate]), [])

    def test_clip_creation_requires_confirmation_and_preserves_original(self) -> None:
        payload = {
            "title": "Practical guide to SQLite query optimization",
            "content": (
                "SQLite query plans help explain how a database executes a statement. "
                "Use indexes to reduce full table scans and keep frequently queried "
                "data fast. Review the plan after changing the schema."
            ),
            "source_type": "text",
            "send_to_inbox": True,
        }

        with _client() as client:
            original_response = client.post("/api/clips", json=payload)
            self.assertEqual(original_response.status_code, 201, original_response.text)
            original_clip = original_response.json()
            store = client.app.state.collection_store
            changes_before_warning = store._connection.total_changes

            warning_response = client.post("/api/clips", json=payload)

            self.assertEqual(warning_response.status_code, 409, warning_response.text)
            warning = warning_response.json()["detail"]
            self.assertEqual(warning["code"], "similar_clips")
            self.assertEqual(
                [clip["id"] for clip in warning["clips"]], [original_clip["id"]]
            )
            self.assertEqual(store._connection.total_changes, changes_before_warning)
            listed_after_warning = client.get("/api/clips")
            self.assertEqual(listed_after_warning.status_code, 200)
            self.assertEqual(len(listed_after_warning.json()), 1)

            confirmed_response = client.post(
                "/api/clips", json={**payload, "confirmed": True}
            )

            self.assertEqual(
                confirmed_response.status_code, 201, confirmed_response.text
            )
            created_clip = confirmed_response.json()
            self.assertNotEqual(created_clip["id"], original_clip["id"])
            listed_after_confirmation = client.get("/api/clips")
            self.assertEqual(listed_after_confirmation.status_code, 200)
            saved_clips = listed_after_confirmation.json()
            self.assertEqual(len(saved_clips), 2)
            preserved_original = next(
                clip for clip in saved_clips if clip["id"] == original_clip["id"]
            )
            self.assertEqual(preserved_original["title"], payload["title"])
            self.assertEqual(preserved_original["content"], payload["content"])

    def test_quick_capture_requires_confirmation_for_similar_text(self) -> None:
        payload = {
            "title": "Practical guide to SQLite query optimization",
            "content": (
                "SQLite query plans help explain how a database executes a statement. "
                "Use indexes to reduce full table scans and keep frequently queried "
                "data fast. Review the plan after changing the schema."
            ),
        }

        with _client() as client:
            original_response = client.post(
                "/api/clips",
                json={
                    **payload,
                    "source_type": "text",
                    "send_to_inbox": True,
                },
            )
            self.assertEqual(original_response.status_code, 201, original_response.text)
            original_clip = original_response.json()
            capture_payload = {"text": payload["content"], "title": payload["title"]}
            store = client.app.state.collection_store
            changes_before_warning = store._connection.total_changes

            warning_response = client.post("/api/quick-capture", json=capture_payload)

            self.assertEqual(warning_response.status_code, 409, warning_response.text)
            warning = warning_response.json()["detail"]
            self.assertEqual(warning["code"], "similar_clips")
            self.assertEqual(
                [clip["id"] for clip in warning["clips"]], [original_clip["id"]]
            )
            self.assertEqual(store._connection.total_changes, changes_before_warning)
            listed_after_warning = client.get("/api/clips")
            self.assertEqual(listed_after_warning.status_code, 200)
            self.assertEqual(len(listed_after_warning.json()), 1)

            confirmed_response = client.post(
                "/api/quick-capture",
                json={**capture_payload, "confirmed": True},
            )

            self.assertEqual(
                confirmed_response.status_code, 201, confirmed_response.text
            )
            created_clip = confirmed_response.json()["clip"]
            self.assertNotEqual(created_clip["id"], original_clip["id"])
            listed_after_confirmation = client.get("/api/clips")
            self.assertEqual(listed_after_confirmation.status_code, 200)
            saved_clips = listed_after_confirmation.json()
            self.assertEqual(len(saved_clips), 2)
            preserved_original = next(
                clip for clip in saved_clips if clip["id"] == original_clip["id"]
            )
            self.assertEqual(preserved_original["title"], payload["title"])
            self.assertEqual(preserved_original["content"], payload["content"])


if __name__ == "__main__":
    unittest.main()
