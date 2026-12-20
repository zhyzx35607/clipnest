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

    def test_title_and_body_search_report_match_details_and_preserve_data(self) -> None:
        with _client() as client:
            collection_response = client.post(
                "/api/collections", json={"name": "Search fixtures"}
            )
            self.assertEqual(
                collection_response.status_code, 201, collection_response.text
            )
            collection_id = collection_response.json()["id"]

            title_response = client.post(
                "/api/clips",
                json={
                    "title": "The TitleNeedle planning note",
                    "url": "https://titles.example.test/plan",
                    "content": "The saved body uses unrelated wording.",
                    "collection_id": collection_id,
                },
            )
            self.assertEqual(title_response.status_code, 201, title_response.text)
            title_clip = title_response.json()

            body_text = (
                "前言说明。" * 18
                + "BodyNeedle appears here. "
                + "正文背景。" * 15
                + "bodyneedle returns near the end."
            )
            body_response = client.post(
                "/api/clips",
                json={
                    "title": "Body search result",
                    "url": "https://docs.example.test/body",
                    "content": body_text,
                    "collection_id": collection_id,
                },
            )
            self.assertEqual(body_response.status_code, 201, body_response.text)
            body_clip = body_response.json()

            other_source_response = client.post(
                "/api/clips",
                json={
                    "title": "Body result from another source",
                    "url": "https://other.example.test/body",
                    "content": "A bodyneedle result from another source.",
                    "collection_id": collection_id,
                },
            )
            self.assertEqual(
                other_source_response.status_code, 201, other_source_response.text
            )
            other_source_clip = other_source_response.json()

            combined_response = client.post(
                "/api/clips",
                json={
                    "title": "Atlas reading plan",
                    "url": "https://atlas.example.test/atlas-guide",
                    "content": "The atlas article body is saved here.",
                    "notes": "Review the atlas annotation.",
                    "tags": ["atlas reference"],
                    "collection_id": collection_id,
                },
            )
            self.assertEqual(
                combined_response.status_code, 201, combined_response.text
            )
            combined_clip = combined_response.json()

            before_clips = client.get("/api/clips")
            self.assertEqual(before_clips.status_code, 200, before_clips.text)
            before_collections = client.get("/api/collections")
            self.assertEqual(
                before_collections.status_code, 200, before_collections.text
            )

            title_search = client.get(
                "/api/clips", params={"q": "TitleNeedle"}
            )
            self.assertEqual(title_search.status_code, 200, title_search.text)
            title_results = title_search.json()
            self.assertEqual([clip["id"] for clip in title_results], [title_clip["id"]])
            self.assertEqual(title_results[0]["match_sources"], ["title"])
            self.assertIsNone(title_results[0]["match_target"])
            self.assertIn("TitleNeedle", title_results[0]["match_excerpt"])

            body_search = client.get(
                "/api/clips",
                params={"q": "bodyneedle", "source": "docs.example.test"},
            )
            self.assertEqual(body_search.status_code, 200, body_search.text)
            body_results = body_search.json()
            self.assertEqual([clip["id"] for clip in body_results], [body_clip["id"]])
            body_match = body_results[0]
            expected_offsets = [
                body_text.index("BodyNeedle"),
                body_text.index("bodyneedle"),
            ]
            self.assertEqual(body_match["match_sources"], ["content"])
            self.assertEqual(body_match["match_target"], "content")
            self.assertEqual(body_match["match_offset"], expected_offsets[0])
            self.assertEqual(
                [hit["offset"] for hit in body_match["match_hits"]], expected_offsets
            )
            self.assertEqual(
                body_match["match_excerpt"], body_match["match_hits"][0]["excerpt"]
            )
            self.assertIn("BodyNeedle", body_match["match_excerpt"])
            self.assertNotIn(other_source_clip["id"], [clip["id"] for clip in body_results])

            combined_search = client.get("/api/clips", params={"q": "atlas"})
            self.assertEqual(combined_search.status_code, 200, combined_search.text)
            combined_results = combined_search.json()
            self.assertEqual(
                [clip["id"] for clip in combined_results], [combined_clip["id"]]
            )
            combined_match = combined_results[0]
            self.assertEqual(
                combined_match["match_sources"],
                ["title", "url", "source_domain", "content", "notes", "tags"],
            )
            self.assertEqual(combined_match["match_target"], "content")
            self.assertEqual(
                combined_match["match_offset"],
                combined_clip["content"].index("atlas"),
            )
            self.assertIn("atlas article body", combined_match["match_excerpt"])

            no_results = client.get(
                "/api/clips",
                params={"q": "no-such-search-marker", "source": "docs.example.test"},
            )
            self.assertEqual(no_results.status_code, 200, no_results.text)
            self.assertEqual(no_results.json(), [])

            after_clips = client.get("/api/clips")
            self.assertEqual(after_clips.status_code, 200, after_clips.text)
            self.assertEqual(after_clips.json(), before_clips.json())
            after_collections = client.get("/api/collections")
            self.assertEqual(
                after_collections.status_code, 200, after_collections.text
            )
            self.assertEqual(after_collections.json(), before_collections.json())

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
