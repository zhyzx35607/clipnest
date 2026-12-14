"""Search and collection filters through the API with a real SQLite database."""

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


class SearchFilterApiTests(unittest.TestCase):
    def test_keyword_matches_title_url_and_notes(self) -> None:
        with _client() as client:
            expected_ids = {}
            for keyword, payload in (
                (
                    "TITLEMARKER",
                    {
                        "title": "Titlemarker reading plan",
                        "url": "https://example.test/first",
                    },
                ),
                (
                    "urlmarker",
                    {
                        "title": "Reference page",
                        "url": "https://example.test/urlmarker",
                    },
                ),
                (
                    "notesmarker",
                    {
                        "title": "Notebook page",
                        "url": "https://example.test/third",
                        "notes": "Saved notesmarker for the next review.",
                    },
                ),
            ):
                response = client.post("/api/clips", json=payload)
                self.assertEqual(response.status_code, 201, response.text)
                expected_ids[keyword] = response.json()["id"]

            for keyword, expected_id in expected_ids.items():
                with self.subTest(keyword=keyword):
                    response = client.get("/api/clips", params={"q": keyword})
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertEqual(
                        [clip["id"] for clip in response.json()], [expected_id]
                    )

    def test_combined_filters_and_clearing_leave_saved_data_unchanged(self) -> None:
        with _client() as client:
            collection_ids = []
            for name in ("Research", "Archive"):
                response = client.post("/api/collections", json={"name": name})
                self.assertEqual(response.status_code, 201, response.text)
                collection_ids.append(response.json()["id"])
            research_id, archive_id = collection_ids

            clip_ids = []
            for title, domain, tag, collection_id in (
                ("Quartz project", "papers.example.test", "work", research_id),
                ("General meeting", "papers.example.test", "work", research_id),
                ("Quartz weekend", "papers.example.test", "personal", research_id),
                ("Quartz mirror", "mirror.example.test", "work", research_id),
                ("Quartz archive", "papers.example.test", "work", archive_id),
            ):
                response = client.post(
                    "/api/clips",
                    json={
                        "title": title,
                        "url": f"https://{domain}/{len(clip_ids)}",
                        "tags": [tag],
                        "notes": "Keep the saved annotation.",
                        "collection_id": collection_id,
                    },
                )
                self.assertEqual(response.status_code, 201, response.text)
                clip_ids.append(response.json()["id"])

            before_clips = client.get("/api/clips")
            self.assertEqual(before_clips.status_code, 200, before_clips.text)
            before_collections = client.get("/api/collections")
            self.assertEqual(before_collections.status_code, 200, before_collections.text)
            combined = {
                "collection": research_id,
                "tag": "work",
                "source": "papers.example.test",
            }
            blank_filters = {"q": "   ", "tag": " ", "source": " "}
            for params, expected_ids in (
                ({"collection": research_id}, clip_ids[:4]),
                ({**combined, "q": "  quartz  "}, [clip_ids[0]]),
                ({**combined, "q": "missing-marker"}, []),
                (combined, clip_ids[:2]),
                ({"collection": research_id, **blank_filters}, clip_ids[:4]),
                (blank_filters, clip_ids),
            ):
                with self.subTest(params=params):
                    response = client.get("/api/clips", params=params)
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertCountEqual(
                        [clip["id"] for clip in response.json()], expected_ids
                    )

            after_clips = client.get("/api/clips")
            self.assertEqual(after_clips.status_code, 200, after_clips.text)
            self.assertEqual(after_clips.json(), before_clips.json())
            after_collections = client.get("/api/collections")
            self.assertEqual(after_collections.status_code, 200, after_collections.text)
            self.assertEqual(after_collections.json(), before_collections.json())


if __name__ == "__main__":
    unittest.main()
