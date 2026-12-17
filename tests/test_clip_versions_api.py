"""Clip version-history endpoints backed by a temporary SQLite database."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from clipnest.app import create_app


class ClipVersionsAPITests(unittest.TestCase):
    def test_lists_diffs_and_restores_clip_versions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            app = create_app(Path(directory) / "clipnest.sqlite3")
            try:
                with TestClient(app) as client:
                    created_response = client.post(
                        "/api/clips",
                        json={
                            "title": "Versioned snippet",
                            "source_type": "code",
                            "content": "print('before')\n",
                            "language": "python",
                            "notes": "Initial notes",
                        },
                    )
                    self.assertEqual(created_response.status_code, 201)
                    clip = created_response.json()

                    update_response = client.patch(
                        f"/api/clips/{clip['id']}",
                        json={
                            "content": "print('after')\n",
                            "notes": "Updated notes",
                        },
                    )
                    self.assertEqual(update_response.status_code, 200)

                    versions_response = client.get(
                        f"/api/clips/{clip['id']}/versions"
                    )
                    self.assertEqual(
                        versions_response.status_code, 200, versions_response.text
                    )
                    versions = versions_response.json()
                    original_version = next(
                        version
                        for version in versions
                        if version["content"] == "print('before')\n"
                    )
                    self.assertEqual(
                        set(original_version),
                        {
                            "id",
                            "clip_id",
                            "created_at",
                            "title",
                            "content",
                            "language",
                            "notes",
                        },
                    )
                    self.assertEqual(original_version["clip_id"], clip["id"])
                    self.assertEqual(original_version["language"], "python")
                    self.assertEqual(original_version["notes"], "Initial notes")

                    diff_response = client.get(
                        f"/api/clips/{clip['id']}/versions/"
                        f"{original_version['id']}/diff"
                    )
                    self.assertEqual(diff_response.status_code, 200, diff_response.text)
                    diff_result = diff_response.json()
                    self.assertEqual(diff_result["version"], original_version)
                    self.assertEqual(
                        diff_result["current"]["content"], "print('after')\n"
                    )
                    self.assertIn("-print('before')", diff_result["diff"])
                    self.assertIn("+print('after')", diff_result["diff"])

                    restore_response = client.post(
                        f"/api/clips/{clip['id']}/versions/"
                        f"{original_version['id']}/restore"
                    )
                    self.assertEqual(
                        restore_response.status_code, 200, restore_response.text
                    )
                    restored_clip = restore_response.json()
                    self.assertEqual(restored_clip["content"], "print('before')\n")
                    self.assertEqual(restored_clip["language"], "python")
                    self.assertEqual(restored_clip["notes"], "Initial notes")

                    versions_after_restore = client.get(
                        f"/api/clips/{clip['id']}/versions"
                    )
                    self.assertEqual(
                        versions_after_restore.status_code,
                        200,
                        versions_after_restore.text,
                    )
                    restored_history = versions_after_restore.json()
                    self.assertEqual(len(restored_history), 2)
                    self.assertEqual(
                        restored_history[0]["content"], "print('after')\n"
                    )
                    self.assertEqual(restored_history[0]["notes"], "Updated notes")
                    self.assertEqual(
                        restored_history[1]["content"], "print('before')\n"
                    )
            finally:
                store = getattr(app.state, "collection_store", None)
                if store is not None:
                    store.close()

    def test_version_endpoints_return_404_for_missing_clip_or_version(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            app = create_app(Path(directory) / "clipnest.sqlite3")
            try:
                with TestClient(app) as client:
                    created_response = client.post(
                        "/api/clips",
                        json={
                            "title": "Versioned snippet",
                            "source_type": "code",
                            "content": "print('hello')\n",
                            "language": "python",
                        },
                    )
                    self.assertEqual(created_response.status_code, 201)
                    clip_id = created_response.json()["id"]
                    missing_clip_id = clip_id + 1000
                    missing_version_id = 1000

                    missing_clip_responses = (
                        client.get(f"/api/clips/{missing_clip_id}/versions"),
                        client.get(
                            f"/api/clips/{missing_clip_id}/versions/"
                            f"{missing_version_id}/diff"
                        ),
                        client.post(
                            f"/api/clips/{missing_clip_id}/versions/"
                            f"{missing_version_id}/restore"
                        ),
                    )
                    for response in missing_clip_responses:
                        self.assertEqual(response.status_code, 404, response.text)

                    missing_version_responses = (
                        client.get(
                            f"/api/clips/{clip_id}/versions/"
                            f"{missing_version_id}/diff"
                        ),
                        client.post(
                            f"/api/clips/{clip_id}/versions/"
                            f"{missing_version_id}/restore"
                        ),
                    )
                    for response in missing_version_responses:
                        self.assertEqual(response.status_code, 404, response.text)
            finally:
                store = getattr(app.state, "collection_store", None)
                if store is not None:
                    store.close()

    def test_patch_accepts_language_without_changing_omitted_fields(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            app = create_app(Path(directory) / "clipnest.sqlite3")
            try:
                with TestClient(app) as client:
                    created_response = client.post(
                        "/api/clips",
                        json={
                            "title": "Language snippet",
                            "source_type": "code",
                            "content": "const answer = 42;",
                            "language": "javascript",
                        },
                    )
                    self.assertEqual(created_response.status_code, 201)
                    clip_id = created_response.json()["id"]

                    language_response = client.patch(
                        f"/api/clips/{clip_id}", json={"language": "typescript"}
                    )
                    self.assertEqual(
                        language_response.status_code, 200, language_response.text
                    )
                    self.assertEqual(language_response.json()["language"], "typescript")

                    title_response = client.patch(
                        f"/api/clips/{clip_id}", json={"title": "Renamed snippet"}
                    )
                    self.assertEqual(title_response.status_code, 200, title_response.text)
                    self.assertEqual(title_response.json()["title"], "Renamed snippet")
                    self.assertEqual(title_response.json()["language"], "typescript")
            finally:
                store = getattr(app.state, "collection_store", None)
                if store is not None:
                    store.close()


if __name__ == "__main__":
    unittest.main()
