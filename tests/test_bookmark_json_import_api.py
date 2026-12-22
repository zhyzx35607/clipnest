"""JSON bookmark backup import endpoint checks."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from clipnest.app import create_app


class BookmarkJSONImportAPITests(unittest.TestCase):
    def test_preview_and_confirm_preserve_json_tags_and_notes(self) -> None:
        backup = {
            "folders": [
                {
                    "name": "Research",
                    "bookmarks": [
                        {
                            "title": "Indexing guide",
                            "url": "https://docs.example.test/indexing",
                            "tags": ["database", "reference"],
                            "notes": "Read chapter three.",
                        }
                    ],
                }
            ]
        }
        with tempfile.TemporaryDirectory() as directory:
            app = create_app(Path(directory) / "clipnest.sqlite3")
            try:
                with TestClient(app) as client:
                    preview_response = client.post(
                        "/api/bookmark-import/preview",
                        json={"json_backup": backup, "folder_mode": "tags"},
                    )
                    self.assertEqual(
                        preview_response.status_code, 200, preview_response.text
                    )
                    preview = preview_response.json()
                    self.assertEqual(
                        preview["bookmarks"][0]["tags"],
                        ["database", "reference", "Research"],
                    )

                    confirm_response = client.post(
                        "/api/bookmark-import/confirm",
                        json={"json_backup": backup, "folder_mode": "tags"},
                    )
                    self.assertEqual(
                        confirm_response.status_code, 200, confirm_response.text
                    )
                    self.assertEqual(confirm_response.json()["imported_count"], 1)

                    clips = client.get("/api/clips").json()
                    self.assertEqual(len(clips), 1)
                    self.assertEqual(
                        clips[0]["tags"], ["database", "reference", "Research"]
                    )
                    self.assertEqual(clips[0]["notes"], "Read chapter three.")
            finally:
                store = getattr(app.state, "collection_store", None)
                if store is not None:
                    store.close()

    def test_collection_mode_keeps_json_tags_and_assigns_folder_collection(self) -> None:
        backup = {
            "folders": [
                {
                    "name": "Travel",
                    "bookmarks": [
                        {
                            "title": "City guide",
                            "url": "https://travel.example.test/city",
                            "tags": ["weekend"],
                            "notes": "",
                        }
                    ],
                }
            ]
        }
        with tempfile.TemporaryDirectory() as directory:
            app = create_app(Path(directory) / "clipnest.sqlite3")
            try:
                with TestClient(app) as client:
                    response = client.post(
                        "/api/bookmark-import/confirm",
                        json={"json_backup": backup, "folder_mode": "collections"},
                    )
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertEqual(response.json()["imported_count"], 1)

                    clip = client.get("/api/clips").json()[0]
                    self.assertEqual(clip["tags"], ["weekend"])
                    collection = next(
                        collection
                        for collection in client.get("/api/collections").json()
                        if collection["name"] == "Travel"
                    )
                    self.assertIn(collection["id"], clip["collection_ids"])
            finally:
                store = getattr(app.state, "collection_store", None)
                if store is not None:
                    store.close()

    def test_import_endpoints_reject_requests_without_a_source(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            app = create_app(Path(directory) / "clipnest.sqlite3")
            try:
                with TestClient(app) as client:
                    for endpoint in (
                        "/api/bookmark-import/preview",
                        "/api/bookmark-import/confirm",
                    ):
                        with self.subTest(endpoint=endpoint):
                            response = client.post(endpoint, json={})
                            self.assertEqual(response.status_code, 422)
                            self.assertIn("required", response.json()["detail"])
            finally:
                store = getattr(app.state, "collection_store", None)
                if store is not None:
                    store.close()

    def test_import_endpoints_reject_malformed_json_bookmark_shapes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            app = create_app(Path(directory) / "clipnest.sqlite3")
            try:
                with TestClient(app) as client:
                    for endpoint in (
                        "/api/bookmark-import/preview",
                        "/api/bookmark-import/confirm",
                    ):
                        with self.subTest(endpoint=endpoint):
                            response = client.post(
                                endpoint,
                                json={"json_backup": {"folders": "invalid"}},
                            )
                            self.assertEqual(response.status_code, 422)
                            self.assertIn("folders", response.json()["detail"])
            finally:
                store = getattr(app.state, "collection_store", None)
                if store is not None:
                    store.close()


if __name__ == "__main__":
    unittest.main()
