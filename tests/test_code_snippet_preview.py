"""Code snippets and legacy clips round-trip through the real API."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from fastapi.testclient import TestClient

from clipnest.app import create_app


@contextmanager
def _client(database_path: Path | None = None) -> Iterator[TestClient]:
    with tempfile.TemporaryDirectory() as directory:
        app = create_app(database_path or Path(directory) / "clipnest.sqlite3")
        try:
            with TestClient(app) as client:
                yield client
        finally:
            store = getattr(app.state, "collection_store", None)
            if store is not None:
                store.close()


class CodeSnippetPreviewTests(unittest.TestCase):
    def test_code_and_plain_text_clips_round_trip_with_optional_language(self) -> None:
        code_content = "\n  def greet(name):\n    return f'Hello, {name}'\n\n"
        with _client() as client:
            code_response = client.post(
                "/api/clips",
                json={
                    "title": "Greeting helper",
                    "source_type": "code",
                    "content": code_content,
                    "language": "  python  ",
                },
            )
            self.assertEqual(code_response.status_code, 201, code_response.text)
            created_code = code_response.json()
            self.assertEqual(created_code["source_type"], "code")
            self.assertEqual(created_code["content"], code_content)
            self.assertEqual(created_code["language"], "python")

            code_read_response = client.get(f"/api/clips/{created_code['id']}")
            self.assertEqual(code_read_response.status_code, 200, code_read_response.text)
            stored_code = code_read_response.json()
            self.assertEqual(stored_code["content"], code_content)
            self.assertEqual(stored_code["language"], "python")

            code_list_response = client.get("/api/clips")
            self.assertEqual(code_list_response.status_code, 200, code_list_response.text)
            listed_code = next(
                clip
                for clip in code_list_response.json()
                if clip["id"] == created_code["id"]
            )
            self.assertEqual(listed_code["content"], code_content)
            self.assertEqual(listed_code["language"], "python")

            updated_code_content = "\n\tprint('updated')\n  "
            update_response = client.patch(
                f"/api/clips/{created_code['id']}",
                json={"content": updated_code_content},
            )
            self.assertEqual(update_response.status_code, 200, update_response.text)
            self.assertEqual(update_response.json()["content"], updated_code_content)

            text_content = "A regular text clip still works."
            text_response = client.post(
                "/api/clips",
                json={
                    "title": "Plain note",
                    "source_type": "text",
                    "content": f"  {text_content}\n",
                },
            )
            self.assertEqual(text_response.status_code, 201, text_response.text)
            created_text = text_response.json()
            self.assertEqual(created_text["source_type"], "text")
            self.assertEqual(created_text["content"], text_content)
            self.assertIsNone(created_text.get("language"))

            text_read_response = client.get(f"/api/clips/{created_text['id']}")
            self.assertEqual(text_read_response.status_code, 200, text_read_response.text)
            stored_text = text_read_response.json()
            self.assertEqual(stored_text["content"], text_content)
            self.assertIsNone(stored_text.get("language"))

            text_update_response = client.patch(
                f"/api/clips/{created_text['id']}",
                json={"content": f"  {text_content}  "},
            )
            self.assertEqual(text_update_response.status_code, 200, text_update_response.text)
            self.assertEqual(text_update_response.json()["content"], text_content)

    def test_code_clips_accept_content_without_a_url_and_reject_whitespace_only(self) -> None:
        with _client() as client:
            response = client.post(
                "/api/clips",
                json={"source_type": "code", "content": "  print('hello')  "},
            )
            self.assertEqual(response.status_code, 201, response.text)
            self.assertEqual(response.json()["content"], "  print('hello')  ")

            empty_response = client.post(
                "/api/clips",
                json={"source_type": "code", "content": " \n\t "},
            )
            self.assertEqual(empty_response.status_code, 422, empty_response.text)

    def test_existing_clip_without_language_remains_readable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "legacy.sqlite3"
            with sqlite3.connect(database_path) as connection:
                connection.execute(
                    """CREATE TABLE clips (
                        id INTEGER PRIMARY KEY,
                        url TEXT NOT NULL DEFAULT '',
                        title TEXT NOT NULL,
                        source_domain TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        content TEXT NOT NULL DEFAULT '',
                        source_type TEXT NOT NULL DEFAULT 'web',
                        notes TEXT NOT NULL DEFAULT '',
                        raw_ocr_text TEXT NOT NULL DEFAULT '',
                        corrected_ocr_text TEXT NOT NULL DEFAULT '',
                        updated_at TEXT,
                        in_inbox INTEGER NOT NULL DEFAULT 0,
                        completed_at TEXT,
                        archived INTEGER NOT NULL DEFAULT 0
                    )"""
                )
                connection.execute(
                    """INSERT INTO clips (
                        id, url, title, source_domain, created_at, content, source_type
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (
                        17,
                        "",
                        "Legacy note",
                        "",
                        "2026-01-01T00:00:00+00:00",
                        "Saved before language metadata existed.",
                        "text",
                    ),
                )

            with _client(database_path) as client:
                response = client.get("/api/clips/17")
                self.assertEqual(response.status_code, 200, response.text)
                legacy_clip = response.json()
                self.assertEqual(
                    legacy_clip["content"], "Saved before language metadata existed."
                )
                self.assertEqual(legacy_clip["source_type"], "text")
                self.assertIsNone(legacy_clip.get("language"))
                self.assertFalse(legacy_clip["favorited"])

                created = client.post(
                    "/api/clips",
                    json={
                        "title": "Code created after migration",
                        "source_type": "code",
                        "content": "print('new schema')",
                    },
                )
                self.assertEqual(created.status_code, 201, created.text)
                new_clip = created.json()
                self.assertFalse(new_clip["favorited"])

                favorite_response = client.patch(
                    f"/api/clips/{new_clip['id']}/favorite",
                    json={"favorited": True},
                )
                self.assertEqual(
                    favorite_response.status_code, 200, favorite_response.text
                )
                self.assertTrue(favorite_response.json()["favorited"])

                favorites_response = client.get(
                    "/api/clips", params={"favorited_only": "true"}
                )
                self.assertEqual(
                    favorites_response.status_code, 200, favorites_response.text
                )
                self.assertEqual(
                    [clip["id"] for clip in favorites_response.json()],
                    [new_clip["id"]],
                )


if __name__ == "__main__":
    unittest.main()
