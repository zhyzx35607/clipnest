"""Integration tests for bulk URL capture."""

from __future__ import annotations

import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from fastapi.testclient import TestClient

from clipnest.app import create_app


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


class BulkURLCaptureTests(unittest.TestCase):
    def test_creates_clips_and_preserves_titles(self) -> None:
        with _client() as client:
            response = client.post(
                "/api/clips/bulk",
                json={
                    "items": [
                        {
                            "url": "https://example.test/bulk-first",
                            "title": "First bulk title",
                        },
                        {"url": "https://example.test/bulk-second"},
                    ]
                },
            )

            self.assertEqual(response.status_code, 200, response.text)
            result = response.json()
            self.assertEqual(result["created_count"], 2)
            self.assertEqual(result["duplicate_count"], 0)
            self.assertEqual(result["invalid_count"], 0)
            self.assertEqual(
                [item["status"] for item in result["results"]],
                ["created", "created"],
            )
            self.assertEqual(result["results"][0]["clip"]["title"], "First bulk title")
            self.assertEqual(
                result["results"][0]["clip"]["url"],
                "https://example.test/bulk-first",
            )
            self.assertEqual(
                result["results"][1]["clip"]["url"],
                "https://example.test/bulk-second",
            )

            listed = client.get("/api/clips")
            self.assertEqual(listed.status_code, 200, listed.text)
            self.assertEqual(len(listed.json()), 2)

    def test_existing_url_is_reported_as_duplicate_without_creating_another_clip(
        self,
    ) -> None:
        with _client() as client:
            original_response = client.post(
                "/api/clips",
                json={
                    "url": "https://example.test/already-saved",
                    "title": "Original title",
                },
            )
            self.assertEqual(original_response.status_code, 201, original_response.text)
            original_clip = original_response.json()

            response = client.post(
                "/api/clips/bulk",
                json={
                    "items": [
                        {
                            "url": "https://example.test/already-saved",
                            "title": "Replacement title",
                        }
                    ]
                },
            )

            self.assertEqual(response.status_code, 200, response.text)
            result = response.json()
            self.assertEqual(result["created_count"], 0)
            self.assertEqual(result["duplicate_count"], 1)
            self.assertEqual(result["invalid_count"], 0)
            duplicate = result["results"][0]
            self.assertEqual(duplicate["status"], "duplicate")
            self.assertEqual(duplicate["clip"]["id"], original_clip["id"])
            self.assertEqual(duplicate["clip"]["title"], "Original title")

            listed = client.get("/api/clips")
            self.assertEqual(listed.status_code, 200, listed.text)
            self.assertEqual(len(listed.json()), 1)
            self.assertEqual(listed.json()[0]["id"], original_clip["id"])

    def test_duplicate_url_in_same_batch_is_created_only_once(self) -> None:
        url = "https://example.test/repeated-in-batch"
        with _client() as client:
            response = client.post(
                "/api/clips/bulk",
                json={
                    "items": [
                        {"url": url, "title": "First title"},
                        {"url": url, "title": "Second title"},
                    ]
                },
            )

            self.assertEqual(response.status_code, 200, response.text)
            result = response.json()
            self.assertEqual(result["created_count"], 1)
            self.assertEqual(result["duplicate_count"], 1)
            self.assertEqual(result["invalid_count"], 0)
            self.assertEqual(
                [item["status"] for item in result["results"]],
                ["created", "duplicate"],
            )
            self.assertEqual(result["results"][0]["clip"]["title"], "First title")
            self.assertEqual(
                result["results"][1]["clip"]["id"],
                result["results"][0]["clip"]["id"],
            )

            listed = client.get("/api/clips")
            self.assertEqual(listed.status_code, 200, listed.text)
            self.assertEqual(len(listed.json()), 1)
            self.assertEqual(listed.json()[0]["url"], url)

    def test_invalid_url_does_not_prevent_other_items_from_being_created(self) -> None:
        with _client() as client:
            response = client.post(
                "/api/clips/bulk",
                json={
                    "items": [
                        {
                            "url": "https://example.test/before-invalid",
                            "title": "Before invalid item",
                        },
                        {"url": "javascript:alert(1)", "title": "Invalid URL"},
                        {
                            "url": "https://example.test/after-invalid",
                            "title": "After invalid item",
                        },
                    ]
                },
            )

            self.assertEqual(response.status_code, 200, response.text)
            result = response.json()
            self.assertEqual(result["created_count"], 2)
            self.assertEqual(result["duplicate_count"], 0)
            self.assertEqual(result["invalid_count"], 1)
            self.assertEqual(
                [item["status"] for item in result["results"]],
                ["created", "invalid", "created"],
            )
            self.assertTrue(result["results"][1]["error"])

            listed = client.get("/api/clips")
            self.assertEqual(listed.status_code, 200, listed.text)
            clips = listed.json()
            self.assertEqual(len(clips), 2)
            self.assertEqual(
                {clip["url"] for clip in clips},
                {
                    "https://example.test/before-invalid",
                    "https://example.test/after-invalid",
                },
            )


if __name__ == "__main__":
    unittest.main()
