"""Tag filtering for code snippets through the real API."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from fastapi.testclient import TestClient

from clipnest.app import create_app
from clipnest.collections import CollectionStore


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
                    "tags": ["python", "backend", "Straße"],
                },
            )
            self.assertEqual(target_response.status_code, 201, target_response.text)
            target = target_response.json()
            self.assertCountEqual(target["tags"], ["python", "backend", "Straße"])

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

            unicode_casefold_results = client.get(
                "/api/clips", params={"tag": "STRASSE"}
            )
            self.assertEqual(
                unicode_casefold_results.status_code,
                200,
                unicode_casefold_results.text,
            )
            self.assertEqual(
                [clip["id"] for clip in unicode_casefold_results.json()],
                [target["id"]],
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

    def test_unicode_tag_search_reads_existing_database_after_reopen(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "legacy.sqlite3"
            with sqlite3.connect(database_path) as connection:
                connection.executescript(
                    """
                    CREATE TABLE clips (
                        id INTEGER PRIMARY KEY,
                        url TEXT NOT NULL DEFAULT '',
                        title TEXT NOT NULL,
                        source_domain TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    );
                    CREATE TABLE clip_tags (
                        clip_id INTEGER NOT NULL REFERENCES clips(id) ON DELETE CASCADE,
                        tag TEXT NOT NULL,
                        PRIMARY KEY (clip_id, tag)
                    );
                    INSERT INTO clips (id, url, title, source_domain, created_at)
                    VALUES (1, '', 'Legacy snippet', '', '2026-01-01T00:00:00+00:00');
                    INSERT INTO clip_tags (clip_id, tag) VALUES (1, 'Straße');
                    """
                )

            store = CollectionStore(database_path)
            try:
                results = store.list_clips(tag="STRASSE")
                self.assertEqual([clip["title"] for clip in results], ["Legacy snippet"])
                self.assertEqual(results[0]["tags"], ["Straße"])
            finally:
                store.close()

            reopened_store = CollectionStore(database_path)
            try:
                results = reopened_store.list_clips(tag="STRASSE")
                self.assertEqual([clip["title"] for clip in results], ["Legacy snippet"])
                self.assertEqual(results[0]["tags"], ["Straße"])
            finally:
                reopened_store.close()


if __name__ == "__main__":
    unittest.main()
