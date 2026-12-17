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
    def test_snippet_query_is_limited_to_code_bodies(self) -> None:
        with _client() as client:
            matching_code = client.post(
                "/api/clips",
                json={
                    "title": "Reusable parser",
                    "source_type": "code",
                    "content": "def compile_marker(value):\n    return value\n",
                },
            )
            self.assertEqual(matching_code.status_code, 201, matching_code.text)
            matching_code_id = matching_code.json()["id"]
            store = client.app.state.collection_store
            with store._connection:
                store._connection.execute(
                    "UPDATE clips SET source_type = ' CODE-SNIPPET ' WHERE id = ?",
                    (matching_code_id,),
                )

            matching_text = client.post(
                "/api/clips",
                json={
                    "title": "Plain text note",
                    "source_type": "text",
                    "content": "The compile_marker appears in this note.",
                },
            )
            self.assertEqual(matching_text.status_code, 201, matching_text.text)

            metadata_only_code = client.post(
                "/api/clips",
                json={
                    "title": "compile_marker reference",
                    "source_type": "code",
                    "content": "def parse(value):\n    return value\n",
                    "tags": ["compile_marker"],
                },
            )
            self.assertEqual(
                metadata_only_code.status_code, 201, metadata_only_code.text
            )

            response = client.get(
                "/api/clips", params={"snippet_q": '"compile_marker"'}
            )

        self.assertEqual(response.status_code, 200, response.text)
        results = response.json()
        self.assertEqual([item["id"] for item in results], [matching_code_id])
        self.assertEqual(results[0]["match_target"], "content")
        self.assertEqual(results[0]["match_phrase"], "compile_marker")

    def test_snippet_query_combines_with_existing_filters(self) -> None:
        with _client() as client:
            collection_response = client.post(
                "/api/collections", json={"name": "Focused snippets"}
            )
            self.assertEqual(collection_response.status_code, 201, collection_response.text)
            collection_id = collection_response.json()["id"]
            other_collection_response = client.post(
                "/api/collections", json={"name": "Other snippets"}
            )
            self.assertEqual(
                other_collection_response.status_code,
                201,
                other_collection_response.text,
            )
            other_collection_id = other_collection_response.json()["id"]

            target_response = client.post(
                "/api/clips",
                json={
                    "url": "https://code.example.test/parser",
                    "title": "Reusable parser",
                    "source_type": "code",
                    "content": "def compile_marker(value):\n    return value\n",
                    "tags": ["python", "utility"],
                    "collection_id": collection_id,
                },
            )
            self.assertEqual(target_response.status_code, 201, target_response.text)
            target_id = target_response.json()["id"]

            decoy_response = client.post(
                "/api/clips",
                json={
                    "url": "https://other.example.test/parser",
                    "title": "Reusable parser",
                    "source_type": "code",
                    "content": "def compile_marker(value):\n    return value\n",
                    "tags": ["python"],
                },
            )
            self.assertEqual(decoy_response.status_code, 201, decoy_response.text)

            archive_response = client.post(
                "/api/clips/archive",
                json={"clip_ids": [target_id], "archived": True},
            )
            self.assertEqual(archive_response.status_code, 200, archive_response.text)

            matching_filters = {
                "snippet_q": '"compile_marker"',
                "q": '"Reusable parser"',
                "tag": "utility",
                "collection": collection_id,
                "source": "code.example.test",
                "archived": "true",
            }
            response = client.get("/api/clips", params=matching_filters)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual([item["id"] for item in response.json()], [target_id])

            for filter_name, filter_value in (
                ("tag", "missing"),
                ("collection", other_collection_id),
                ("source", "wrong.example.test"),
                ("archived", "false"),
                ("q", '"Different title"'),
            ):
                with self.subTest(filter_name=filter_name):
                    params = {**matching_filters, filter_name: filter_value}
                    filtered_response = client.get("/api/clips", params=params)
                    self.assertEqual(
                        filtered_response.status_code,
                        200,
                        filtered_response.text,
                    )
                    self.assertEqual(filtered_response.json(), [])

    def test_code_body_query_combines_with_title_tag_search_and_preserves_text(self) -> None:
        with _client() as client:
            source_text = "\n\tdef format_name(value):\n\t    return value.strip()  \n"
            create_response = client.post(
                "/api/clips",
                json={
                    "title": "String formatter",
                    "source_type": "code",
                    "content": source_text,
                    "language": "python",
                    "tags": ["python", "utilities"],
                },
            )
            self.assertEqual(create_response.status_code, 201, create_response.text)
            snippet = create_response.json()
            self.assertEqual(snippet["content"], source_text)

            other_response = client.post(
                "/api/clips",
                json={
                    "title": "Different formatter",
                    "source_type": "code",
                    "content": "def format_date(value):\n    return value\n",
                    "tags": ["python"],
                },
            )
            self.assertEqual(other_response.status_code, 201, other_response.text)

            body_results = client.get(
                "/api/clips", params={"q": '"format_name"'}
            )
            self.assertEqual(body_results.status_code, 200, body_results.text)
            self.assertEqual(
                [item["id"] for item in body_results.json()], [snippet["id"]]
            )
            self.assertIn("content", body_results.json()[0]["match_sources"])
            self.assertEqual(body_results.json()[0]["match_target"], "content")
            self.assertEqual(
                body_results.json()[0]["match_offset"], source_text.index("format_name")
            )

            combined_results = client.get(
                "/api/clips",
                params={"q": '"format_name"', "tag": "utilities"},
            )
            self.assertEqual(combined_results.status_code, 200, combined_results.text)
            self.assertEqual(
                [item["id"] for item in combined_results.json()], [snippet["id"]]
            )
            excluded_results = client.get(
                "/api/clips", params={"q": '"format_name"', "tag": "python"}
            )
            self.assertEqual(excluded_results.status_code, 200, excluded_results.text)
            self.assertEqual(
                [item["id"] for item in excluded_results.json()], [snippet["id"]]
            )

            title_results = client.get(
                "/api/clips", params={"q": '"String formatter"'}
            )
            self.assertEqual(title_results.status_code, 200, title_results.text)
            self.assertEqual(
                [item["id"] for item in title_results.json()], [snippet["id"]]
            )
            tag_results = client.get(
                "/api/clips", params={"q": '"utilities"'}
            )
            self.assertEqual(tag_results.status_code, 200, tag_results.text)
            self.assertEqual(
                [item["id"] for item in tag_results.json()], [snippet["id"]]
            )

            updated_text = "\n\tdef format_label(value):\n\t    return value.upper()  \n"
            update_response = client.patch(
                f"/api/clips/{snippet['id']}", json={"content": updated_text}
            )
            self.assertEqual(update_response.status_code, 200, update_response.text)
            self.assertEqual(update_response.json()["content"], updated_text)
            self.assertEqual(
                client.get("/api/clips", params={"q": '"format_label"'}).json()[0][
                    "content"
                ],
                updated_text,
            )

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
