"""Favorite state and filtering for code snippets through the real API."""

from __future__ import annotations

import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from fastapi.testclient import TestClient

from clipnest.app import create_app


@contextmanager
def _client(database_path: Path) -> Iterator[TestClient]:
    app = create_app(database_path)
    try:
        with TestClient(app) as client:
            yield client
    finally:
        store = getattr(app.state, "collection_store", None)
        if store is not None:
            store.close()


class SnippetFavoritesTests(unittest.TestCase):
    def test_favorite_state_persists_filters_and_can_be_cleared(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "clipnest.sqlite3"
            with _client(database_path) as client:
                created = client.post(
                    "/api/clips",
                    json={
                        "title": "Favorite target snippet",
                        "source_type": "code",
                        "content": "def favorite_target():\n    return True\n",
                        "language": "python",
                    },
                )
                self.assertEqual(created.status_code, 201, created.text)
                target = created.json()
                self.assertFalse(target["favorited"])

                other = client.post(
                    "/api/clips",
                    json={
                        "title": "Unfavorited snippet",
                        "source_type": "code",
                        "content": "def other_snippet():\n    return False\n",
                    },
                )
                self.assertEqual(other.status_code, 201, other.text)
                other_id = other.json()["id"]

                plain_text = client.post(
                    "/api/clips",
                    json={
                        "title": "Plain text clip",
                        "source_type": "text",
                        "content": "This is not code.",
                    },
                )
                self.assertEqual(plain_text.status_code, 201, plain_text.text)
                rejected_favorite = client.patch(
                    f"/api/clips/{plain_text.json()['id']}/favorite",
                    json={"favorited": True},
                )
                self.assertEqual(rejected_favorite.status_code, 400)

                favorite_response = client.patch(
                    f"/api/clips/{target['id']}/favorite",
                    json={"favorited": True},
                )
                self.assertEqual(
                    favorite_response.status_code, 200, favorite_response.text
                )
                self.assertTrue(favorite_response.json()["favorited"])

                filtered = client.get(
                    "/api/clips", params={"favorited_only": "true"}
                )
                self.assertEqual(filtered.status_code, 200, filtered.text)
                self.assertEqual(
                    [clip["id"] for clip in filtered.json()], [target["id"]]
                )

            with _client(database_path) as client:
                detail = client.get(f"/api/clips/{target['id']}")
                self.assertEqual(detail.status_code, 200, detail.text)
                self.assertTrue(detail.json()["favorited"])

                filtered = client.get(
                    "/api/clips", params={"favorited_only": "true"}
                )
                self.assertEqual(filtered.status_code, 200, filtered.text)
                self.assertEqual(
                    [clip["id"] for clip in filtered.json()], [target["id"]]
                )
                self.assertNotIn(other_id, [clip["id"] for clip in filtered.json()])

                unfavorite_response = client.patch(
                    f"/api/clips/{target['id']}/favorite",
                    json={"favorited": False},
                )
                self.assertEqual(
                    unfavorite_response.status_code, 200, unfavorite_response.text
                )
                self.assertFalse(unfavorite_response.json()["favorited"])

                filtered_after_unfavorite = client.get(
                    "/api/clips", params={"favorited_only": "true"}
                )
                self.assertEqual(
                    filtered_after_unfavorite.status_code,
                    200,
                    filtered_after_unfavorite.text,
                )
                self.assertEqual(filtered_after_unfavorite.json(), [])

    def test_favorite_filter_combines_with_collection_tag_search_and_archive(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "clipnest.sqlite3"
            with _client(database_path) as client:
                collection_ids = {}
                for name in ("Favorite collection", "Other collection"):
                    response = client.post("/api/collections", json={"name": name})
                    self.assertEqual(response.status_code, 201, response.text)
                    collection_ids[name] = response.json()["id"]

                snippets = {}
                records = {
                    "target": ("Needle favorite target", "python", "Favorite collection"),
                    "other_collection": (
                        "Needle favorite target",
                        "python",
                        "Other collection",
                    ),
                    "other_tag": ("Needle favorite target", "rust", "Favorite collection"),
                    "other_search": (
                        "Different favorite target",
                        "python",
                        "Favorite collection",
                    ),
                    "unarchived": (
                        "Needle favorite target",
                        "python",
                        "Favorite collection",
                    ),
                    "not_favorited": (
                        "Needle favorite target",
                        "python",
                        "Favorite collection",
                    ),
                }
                for key, (title, tag, collection_name) in records.items():
                    response = client.post(
                        "/api/clips",
                        json={
                            "title": title,
                            "source_type": "code",
                            "content": f"def {key}():\n    return True\n",
                            "tags": [tag],
                            "collection_id": collection_ids[collection_name],
                        },
                    )
                    self.assertEqual(response.status_code, 201, response.text)
                    snippets[key] = response.json()["id"]

                    if key != "not_favorited":
                        favorite_response = client.patch(
                            f"/api/clips/{snippets[key]}/favorite",
                            json={"favorited": True},
                        )
                        self.assertEqual(
                            favorite_response.status_code,
                            200,
                            favorite_response.text,
                        )

                archive_response = client.post(
                    "/api/clips/archive",
                    json={
                        "clip_ids": [
                            snippets[key]
                            for key in (
                                "target",
                                "other_collection",
                                "other_tag",
                                "other_search",
                            )
                        ],
                        "archived": True,
                    },
                )
                self.assertEqual(archive_response.status_code, 200, archive_response.text)

                def filtered_ids(**filters: object) -> set[int]:
                    response = client.get(
                        "/api/clips", params={"favorited_only": "true", **filters}
                    )
                    self.assertEqual(response.status_code, 200, response.text)
                    return {clip["id"] for clip in response.json()}

                target_id = snippets["target"]
                with self.subTest(filter="collection"):
                    ids = filtered_ids(collection=collection_ids["Favorite collection"])
                    self.assertIn(target_id, ids)
                    self.assertNotIn(snippets["other_collection"], ids)
                    self.assertNotIn(snippets["not_favorited"], ids)
                with self.subTest(filter="tag"):
                    ids = filtered_ids(tag="python")
                    self.assertIn(target_id, ids)
                    self.assertNotIn(snippets["other_tag"], ids)
                    self.assertNotIn(snippets["not_favorited"], ids)
                with self.subTest(filter="search"):
                    ids = filtered_ids(q="Needle")
                    self.assertIn(target_id, ids)
                    self.assertNotIn(snippets["other_search"], ids)
                    self.assertNotIn(snippets["not_favorited"], ids)
                with self.subTest(filter="archive"):
                    ids = filtered_ids(archived="true")
                    self.assertIn(target_id, ids)
                    self.assertNotIn(snippets["unarchived"], ids)
                    self.assertNotIn(snippets["not_favorited"], ids)

                combined_ids = filtered_ids(
                    collection=collection_ids["Favorite collection"],
                    tag="python",
                    q="Needle",
                    archived="true",
                )
                self.assertEqual(combined_ids, {target_id})


if __name__ == "__main__":
    unittest.main()
