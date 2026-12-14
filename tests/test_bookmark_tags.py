"""API behavior for tags on saved clips."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from clipnest.app import create_app


class BookmarkTagApiTests(unittest.TestCase):
    def test_create_edit_and_filter_clips_by_tag_and_search_together(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            app = create_app(Path(directory) / "clipnest.sqlite3")
            try:
                with TestClient(app) as client:
                    target_response = client.post(
                        "/api/clips",
                        json={
                            "url": "https://example.test/roadmap",
                            "title": "Roadmap token for 2026",
                            "tags": ["alpha", "beta"],
                        },
                    )
                    self.assertEqual(
                        target_response.status_code, 201, target_response.text
                    )
                    target = target_response.json()
                    self.assertEqual(target["tags"], ["alpha", "beta"])

                    same_tag_without_search_match = client.post(
                        "/api/clips",
                        json={
                            "url": "https://example.test/other",
                            "title": "Unrelated reference",
                            "tags": ["alpha", "beta"],
                        },
                    )
                    self.assertEqual(
                        same_tag_without_search_match.status_code,
                        201,
                        same_tag_without_search_match.text,
                    )

                    search_match_without_tag = client.post(
                        "/api/clips",
                        json={
                            "url": "https://example.test/elsewhere",
                            "title": "Roadmap token elsewhere",
                            "tags": ["gamma"],
                        },
                    )
                    self.assertEqual(
                        search_match_without_tag.status_code,
                        201,
                        search_match_without_tag.text,
                    )

                    update_response = client.patch(
                        f"/api/clips/{target['id']}",
                        json={"tags": ["beta", "gamma"]},
                    )
                    self.assertEqual(update_response.status_code, 200, update_response.text)
                    self.assertEqual(update_response.json()["tags"], ["beta", "gamma"])

                    combined_results = client.get(
                        "/api/clips",
                        params={"tag": "beta", "q": "roadmap"},
                    )
                    self.assertEqual(combined_results.status_code, 200)

                    replaced_tag_results = client.get(
                        "/api/clips",
                        params={"tag": "alpha", "q": "roadmap"},
                    )
                    self.assertEqual(replaced_tag_results.status_code, 200)

            finally:
                store = getattr(app.state, "collection_store", None)
                if store is not None:
                    store.close()

        self.assertEqual(
            [clip["id"] for clip in combined_results.json()], [target["id"]]
        )
        self.assertEqual(replaced_tag_results.json(), [])


if __name__ == "__main__":
    unittest.main()
