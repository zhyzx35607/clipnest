"""Similar-snippet lookup through the ClipNest API."""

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


class SnippetSimilarityAPITests(unittest.TestCase):
    BASE_CONTENT = (
        "Deployment checklist:\n"
        "- Verify the database backup completed.\n"
        "- Run migrations in staging first.\n"
        "- Confirm health checks before rollout."
    )

    def _create_snippet(
        self, client: TestClient, title: str, content: str
    ) -> dict[str, object]:
        response = client.post(
            "/api/clips",
            json={"title": title, "content": content, "source_type": "text"},
        )
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def test_returns_exact_and_similar_matches_without_the_source_clip(self) -> None:
        with _client() as client:
            source = self._create_snippet(client, "Source", self.BASE_CONTENT)
            exact = self._create_snippet(client, "Exact copy", self.BASE_CONTENT)
            similar = self._create_snippet(
                client,
                "Expanded copy",
                self.BASE_CONTENT + "\n- Record the release identifier for the audit log.",
            )
            self._create_snippet(
                client,
                "Unrelated",
                "Incident response:\n- Page the service owner.\n- Confirm recovery.",
            )

            response = client.get(f"/api/clips/{source['id']}/similar")

        self.assertEqual(response.status_code, 200, response.text)
        matches = response.json()
        self.assertEqual([match["id"] for match in matches], [exact["id"], similar["id"]])
        exact_match, similar_match = matches
        self.assertEqual(exact_match["match_type"], "exact")
        self.assertEqual(exact_match["similarity"], 1.0)
        self.assertEqual(exact_match["matched_length"], len(self.BASE_CONTENT))
        self.assertEqual(similar_match["match_type"], "similar")
        self.assertGreaterEqual(similar_match["similarity"], 0.72)
        self.assertLess(similar_match["similarity"], 1.0)
        self.assertGreater(similar_match["matched_length"], 0)
        self.assertNotIn(source["id"], [match["id"] for match in matches])

    def test_returns_empty_list_when_no_clip_body_matches(self) -> None:
        with _client() as client:
            source = self._create_snippet(
                client,
                "No matches",
                "Quarterly reading list:\n- Review accessibility findings.\n"
                "- Schedule participant interviews.",
            )

            response = client.get(f"/api/clips/{source['id']}/similar")

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), [])

    def test_missing_clip_returns_not_found(self) -> None:
        with _client() as client:
            response = client.get("/api/clips/987654/similar")

        self.assertEqual(response.status_code, 404, response.text)


if __name__ == "__main__":
    unittest.main()
