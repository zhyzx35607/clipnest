"""Tag filtering for code snippets through the real API."""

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


class SnippetTagSearchTests(unittest.TestCase):
    def test_code_clip_tag_search_matches_exact_tags_and_tracks_edits(self) -> None:
        with _client() as client:
            target_response = client.post(
                "/api/clips",
                json={
                    "title": "Python helper",
                    "source_type": "code",
                    "content": "def greet():\n    return 'hello'\n",
                    "language": "python",
                    "tags": ["python", "backend"],
                },
            )
            self.assertEqual(target_response.status_code, 201, target_response.text)
            target = target_response.json()
            self.assertCountEqual(target["tags"], ["python", "backend"])

            substring_response = client.post(
                "/api/clips",
                json={
                    "title": "Python tooling",
                    "source_type": "code",
                    "content": "print('tooling')",
                    "tags": ["python-tools"],
                },
            )
            self.assertEqual(substring_response.status_code, 201, substring_response.text)

            other_tag_response = client.post(
                "/api/clips",
                json={
                    "title": "Backend helper",
                    "source_type": "code",
                    "content": "print('backend')",
                    "tags": ["backend"],
                },
            )
            self.assertEqual(other_tag_response.status_code, 201, other_tag_response.text)
            other_tag = other_tag_response.json()

            python_results = client.get("/api/clips", params={"tag": "python"})
            self.assertEqual(python_results.status_code, 200, python_results.text)
            self.assertEqual(
                [clip["id"] for clip in python_results.json()], [target["id"]]
            )

            update_response = client.patch(
                f"/api/clips/{target['id']}",
                json={"tags": ["rust", "systems"]},
            )
            self.assertEqual(update_response.status_code, 200, update_response.text)
            self.assertEqual(update_response.json()["tags"], ["rust", "systems"])

            detail_response = client.get(f"/api/clips/{target['id']}")
            self.assertEqual(detail_response.status_code, 200, detail_response.text)
            self.assertEqual(detail_response.json()["tags"], ["rust", "systems"])

            rust_results = client.get("/api/clips", params={"tag": "rust"})
            self.assertEqual(rust_results.status_code, 200, rust_results.text)
            self.assertEqual([clip["id"] for clip in rust_results.json()], [target["id"]])

            backend_results = client.get("/api/clips", params={"tag": "backend"})
            self.assertEqual(backend_results.status_code, 200, backend_results.text)
            self.assertEqual(
                [clip["id"] for clip in backend_results.json()], [other_tag["id"]]
            )

            missing_results = client.get(
                "/api/clips", params={"tag": "unmatched-tag"}
            )
            self.assertEqual(missing_results.status_code, 200, missing_results.text)
            self.assertEqual(missing_results.json(), [])


if __name__ == "__main__":
    unittest.main()
