"""Saved-search API validation and persistence behavior."""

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
    with tempfile.TemporaryDirectory(prefix="clipnest-saved-searches-api-") as directory:
        app = create_app(Path(directory) / "clipnest.sqlite3")
        try:
            with TestClient(app) as client:
                yield client
        finally:
            store = getattr(app.state, "collection_store", None)
            if store is not None:
                store.close()


class SavedSearchApiTests(unittest.TestCase):
    def test_create_list_and_read_saved_search(self) -> None:
        with _client() as client:
            created = client.post(
                "/api/saved-searches",
                json={
                    "name": "  Research  ",
                    "filters": {
                        "collection": None,
                        "q": "climate",
                        "tags": ["research"],
                        "archived": "unarchived",
                        "favorited_only": True,
                    },
                },
            )

            self.assertEqual(created.status_code, 201, created.text)
            saved_search = created.json()
            self.assertEqual(saved_search["name"], "Research")
            self.assertEqual(
                saved_search["filters"],
                {
                    "q": "climate",
                    "tags": ["research"],
                    "archived": "unarchived",
                    "favorited_only": True,
                },
            )
            self.assertIn("id", saved_search)
            self.assertIn("created_at", saved_search)

            listed = client.get("/api/saved-searches")
            self.assertEqual(listed.status_code, 200, listed.text)
            self.assertEqual(listed.json(), [saved_search])

            read = client.get(f"/api/saved-searches/{saved_search['id']}")
            self.assertEqual(read.status_code, 200, read.text)
            self.assertEqual(read.json(), saved_search)

    def test_invalid_filters_are_rejected(self) -> None:
        invalid_filters = (
            {"unsupported": "value"},
            {"collection": 0},
            {"tags": "research"},
            {"archived": "sometimes"},
        )
        with _client() as client:
            for filters in invalid_filters:
                with self.subTest(filters=filters):
                    response = client.post(
                        "/api/saved-searches",
                        json={"name": "Research", "filters": filters},
                    )
                    self.assertEqual(response.status_code, 422, response.text)

    def test_missing_saved_search_returns_not_found(self) -> None:
        with _client() as client:
            response = client.get("/api/saved-searches/999999")

            self.assertEqual(response.status_code, 404, response.text)


if __name__ == "__main__":
    unittest.main()
