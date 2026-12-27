"""Read-only bookmark previews and conservative HTML import regression checks."""

from __future__ import annotations

from contextlib import contextmanager
from html import escape
from pathlib import Path
import sqlite3
import tempfile
from typing import Iterator
import unittest

from fastapi.testclient import TestClient

from clipnest.app import create_app


MIXED_BOOKMARK_HTML = """<!DOCTYPE NETSCAPE-Bookmark-file-1>
<DL><p>
  <DT><H3>Existing Only Folder</H3><DL><p>
    <DT><A HREF="https://saved.example.test/guide">Replacement title</A>
    <DD>Replacement notes must not overwrite saved notes.
  </DL><p>
  <DT><H3>New Folder</H3><DL><p>
    <DT><A HREF="https://new.example.test/guide">First new title</A>
    <DD>First new notes.
  </DL><p>
  <DT><H3>Duplicate Only Folder</H3><DL><p>
    <DT><A HREF="https://new.example.test/guide">Later duplicate title</A>
    <DD>Later duplicate notes.
  </DL><p>
</DL><p>
"""


@contextmanager
def _client() -> Iterator[tuple[TestClient, Path]]:
    with tempfile.TemporaryDirectory() as directory:
        database = Path(directory) / "clipnest.sqlite3"
        app = create_app(database)
        try:
            with TestClient(app) as client:
                yield client, database
        finally:
            store = getattr(app.state, "collection_store", None)
            if store is not None:
                store.close()


def _snapshot(database: Path) -> tuple[str, ...]:
    with sqlite3.connect(database) as connection:
        return tuple(connection.iterdump())


class BookmarkImportPreviewTests(unittest.TestCase):
    def _create_clip(self, client: TestClient, **payload: object) -> dict:
        response = client.post("/api/clips", json=payload)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def _create_collection(self, client: TestClient, name: str) -> dict:
        response = client.post("/api/collections", json={"name": name})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def test_preview_classifies_rows_and_all_saved_matches_without_writes(self) -> None:
        with _client() as (client, database):
            self._create_collection(client, "Original collection")
            saved = [
                self._create_clip(
                    client,
                    url="https://saved.example.test/guide",
                    title=title,
                    notes=f"Notes for {title}",
                    tags=[title],
                )
                for title in ("First saved title", "Second saved title")
            ]
            collections_before = client.get("/api/collections").json()
            snapshot_before = _snapshot(database)
            store = client.app.state.collection_store
            changes_before = store._connection.total_changes

            response = client.post(
                "/api/bookmark-import/preview",
                json={"html": MIXED_BOOKMARK_HTML, "folder_mode": "collections"},
            )

            self.assertEqual(response.status_code, 200, response.text)
            preview = response.json()
            self.assertEqual(preview["new_count"], 1)
            self.assertEqual(preview["existing_count"], 1)
            self.assertEqual(preview["file_duplicate_count"], 1)
            self.assertEqual(preview["count"], 3)
            self.assertEqual(preview["valid_count"], 3)
            self.assertEqual(preview["total_count"], 3)
            self.assertEqual(preview["invalid_count"], 0)
            self.assertEqual(preview["invalid_bookmarks"], [])
            self.assertEqual(preview["importable_count"], 1)
            self.assertEqual(preview["duplicate_count"], 2)
            self.assertEqual(preview["folder_mode"], "collections")
            self.assertEqual(preview["duplicate_mode"], "skip")
            existing, new, duplicate = preview["bookmarks"]
            self.assertEqual(
                [record["status"] for record in preview["bookmarks"]],
                ["existing", "new", "file_duplicate"],
            )
            self.assertEqual(
                {clip["id"]: clip for clip in existing["existing_clips"]},
                {
                    clip["id"]: {
                        "id": clip["id"],
                        "title": clip["title"],
                        "url": clip["url"],
                    }
                    for clip in saved
                },
            )
            self.assertEqual(new["existing_clips"], [])
            self.assertEqual(duplicate["existing_clips"], [])
            self.assertIsNone(existing["duplicate_of_index"])
            self.assertIsNone(new["duplicate_of_index"])
            self.assertEqual(duplicate["duplicate_of_index"], 1)
            self.assertEqual(
                [record["duplicate"] for record in preview["bookmarks"]],
                [True, False, True],
            )
            self.assertTrue(all(record["valid"] for record in preview["bookmarks"]))
            self.assertEqual(new["title"], "First new title")
            self.assertEqual(new["url"], "https://new.example.test/guide")
            self.assertEqual(new["description"], "First new notes.")
            self.assertEqual(new["folders"], ["New Folder"])
            self.assertEqual(new["tags"], ["New Folder"])
            self.assertEqual(store._connection.total_changes, changes_before)
            self.assertEqual(_snapshot(database), snapshot_before)
            self.assertEqual(client.get("/api/collections").json(), collections_before)

    def test_confirm_adds_only_new_and_keeps_saved_records_and_associations(self) -> None:
        with _client() as (client, database):
            collections = [
                self._create_collection(client, name)
                for name in ("Original research", "Original reference")
            ]
            for title in ("Saved title one", "Saved title two"):
                saved = self._create_clip(
                    client,
                    url="https://saved.example.test/guide",
                    title=title,
                    notes=f"Original notes for {title}",
                    tags=["original", title],
                    content=f"Original content for {title}",
                    collection_id=collections[0]["id"],
                )
                response = client.put(
                    f"/api/collections/{collections[1]['id']}/clips/{saved['id']}"
                )
                self.assertEqual(response.status_code, 200, response.text)
            saved_before = {
                clip["id"]: clip for clip in client.get("/api/clips").json()
            }
            collections_before = client.get("/api/collections").json()
            payload = {"html": MIXED_BOOKMARK_HTML, "folder_mode": "collections"}

            response = client.post("/api/bookmark-import/confirm", json=payload)

            self.assertEqual(response.status_code, 200, response.text)
            result = response.json()
            self.assertEqual(result["imported_count"], 1)
            self.assertEqual(result["updated_count"], 0)
            self.assertEqual(result["skipped_count"], 2)
            self.assertEqual(result["invalid_count"], 0)
            self.assertEqual(result["updated_clip_ids"], [])
            self.assertEqual(len(result["clip_ids"]), 1)
            clips_after = {
                clip["id"]: clip for clip in client.get("/api/clips").json()
            }
            self.assertEqual(len(clips_after), 3)
            for clip_id, original in saved_before.items():
                self.assertEqual(clips_after[clip_id], original)
                self.assertEqual(
                    set(clips_after[clip_id]["collection_ids"]),
                    {collection["id"] for collection in collections},
                )
            imported = clips_after[result["clip_ids"][0]]
            self.assertEqual(imported["title"], "First new title")
            self.assertEqual(imported["notes"], "First new notes.")
            self.assertEqual(imported["url"], "https://new.example.test/guide")
            self.assertEqual(len(result["collections"]), 1)
            self.assertEqual(result["collections"][0]["name"], "New Folder")
            self.assertEqual(
                imported["collection_ids"], [result["collections"][0]["id"]]
            )
            all_collections = client.get("/api/collections").json()
            self.assertEqual(
                {collection["name"] for collection in all_collections},
                {"Original research", "Original reference", "New Folder"},
            )
            self.assertEqual(
                [
                    collection
                    for collection in all_collections
                    if collection["name"] != "New Folder"
                ],
                collections_before,
            )
            snapshot_before_repeat = _snapshot(database)
            store = client.app.state.collection_store
            changes_before_repeat = store._connection.total_changes

            repeated = client.post("/api/bookmark-import/confirm", json=payload)

            self.assertEqual(repeated.status_code, 200, repeated.text)
            self.assertEqual(repeated.json()["imported_count"], 0)
            self.assertEqual(repeated.json()["updated_count"], 0)
            self.assertEqual(repeated.json()["skipped_count"], 3)
            self.assertEqual(repeated.json()["clip_ids"], [])
            self.assertEqual(repeated.json()["updated_clip_ids"], [])
            self.assertEqual(repeated.json()["collections"], [])
            self.assertEqual(store._connection.total_changes, changes_before_repeat)
            self.assertEqual(_snapshot(database), snapshot_before_repeat)

    def test_url_comparison_keeps_scheme_query_fragment_and_case_distinct(self) -> None:
        urls = [
            "https://Example.test/Guide?item=One&sort=asc#Part",
            "http://Example.test/Guide?item=One&sort=asc#Part",
            "HTTPS://Example.test/Guide?item=One&sort=asc#Part",
            "https://example.test/Guide?item=One&sort=asc#Part",
            "https://Example.test/guide?item=One&sort=asc#Part",
            "https://Example.test/Guide?item=one&sort=asc#Part",
            "https://Example.test/Guide?sort=asc&item=One#Part",
            "https://Example.test/Guide?item=One&sort=asc#part",
            "https://Example.test/Guide?item=One&sort=asc",
            "https://Example.test/Guide#Part",
        ]
        source = "<DL><p>" + "".join(
            f'<DT><A HREF="{escape(url, quote=True)}">Variant {index}</A>'
            for index, url in enumerate(urls)
        ) + "</DL><p>"
        with _client() as (client, _database):
            saved = self._create_clip(client, url=urls[0], title="Saved exact URL")

            response = client.post(
                "/api/bookmark-import/preview", json={"html": source}
            )

            self.assertEqual(response.status_code, 200, response.text)
            preview = response.json()
            self.assertEqual(preview["new_count"], len(urls) - 1)
            self.assertEqual(preview["existing_count"], 1)
            self.assertEqual(preview["file_duplicate_count"], 0)
            self.assertEqual(
                [record["url"] for record in preview["bookmarks"]], urls
            )
            self.assertEqual(
                [record["status"] for record in preview["bookmarks"]],
                ["existing"] + ["new"] * (len(urls) - 1),
            )

            confirmation = client.post(
                "/api/bookmark-import/confirm", json={"html": source}
            )

            self.assertEqual(confirmation.status_code, 200, confirmation.text)
            self.assertEqual(confirmation.json()["imported_count"], len(urls) - 1)
            self.assertEqual(confirmation.json()["updated_count"], 0)
            self.assertEqual(confirmation.json()["skipped_count"], 1)
            clips = client.get("/api/clips").json()
            self.assertEqual({clip["url"] for clip in clips}, set(urls))
            self.assertEqual(len(clips), len(urls))
            self.assertEqual(next(clip for clip in clips if clip["id"] == saved["id"]), saved)

    def test_confirm_rechecks_url_saved_elsewhere_after_preview_without_writes(self) -> None:
        source = """<DL><p><DT><H3>Must not be created</H3><DL><p>
          <DT><A HREF="https://race.example.test/guide">Imported replacement</A>
          <DD>Imported replacement notes.
        </DL><p></DL><p>"""
        payload = {"html": source, "folder_mode": "collections"}
        with _client() as (client, database):
            collection = self._create_collection(client, "Captured elsewhere")
            preview = client.post("/api/bookmark-import/preview", json=payload)
            self.assertEqual(preview.status_code, 200, preview.text)
            self.assertEqual(preview.json()["new_count"], 1)
            self.assertEqual(preview.json()["bookmarks"][0]["status"], "new")
            saved = self._create_clip(
                client,
                url="https://race.example.test/guide",
                title="Saved through another entry point",
                notes="Preserve independently captured notes.",
                tags=["independent"],
                collection_id=collection["id"],
            )
            snapshot_before = _snapshot(database)
            store = client.app.state.collection_store
            changes_before = store._connection.total_changes

            response = client.post("/api/bookmark-import/confirm", json=payload)

            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["imported_count"], 0)
            self.assertEqual(response.json()["updated_count"], 0)
            self.assertEqual(response.json()["skipped_count"], 1)
            self.assertEqual(response.json()["clip_ids"], [])
            self.assertEqual(response.json()["collections"], [])
            self.assertEqual(client.get("/api/clips").json(), [saved])
            self.assertEqual(store._connection.total_changes, changes_before)
            self.assertEqual(_snapshot(database), snapshot_before)

    def test_html_update_mode_is_rejected_by_both_endpoints_without_writes(self) -> None:
        with _client() as (client, database):
            collection = self._create_collection(client, "Original collection")
            self._create_clip(
                client,
                url="https://saved.example.test/guide",
                title="Original title",
                notes="Original notes",
                tags=["original"],
                collection_id=collection["id"],
            )
            snapshot_before = _snapshot(database)
            store = client.app.state.collection_store
            changes_before = store._connection.total_changes
            for endpoint in ("preview", "confirm"):
                for folder_mode in ("tags", "collections"):
                    with self.subTest(endpoint=endpoint, folder_mode=folder_mode):
                        response = client.post(
                            f"/api/bookmark-import/{endpoint}",
                            json={
                                "html": MIXED_BOOKMARK_HTML,
                                "folder_mode": folder_mode,
                                "duplicate_mode": "update",
                            },
                        )

                        self.assertEqual(response.status_code, 422, response.text)
                        self.assertEqual(
                            store._connection.total_changes, changes_before
                        )
                        self.assertEqual(_snapshot(database), snapshot_before)

    def test_json_backup_update_mode_still_restores_metadata_and_collection(self) -> None:
        with _client() as (client, _database):
            original_collection = self._create_collection(client, "Original collection")
            saved = self._create_clip(
                client,
                url="https://saved.example.test/guide",
                title="Old title",
                notes="Old notes",
                tags=["old"],
                collection_id=original_collection["id"],
            )
            payload = {
                "folder_mode": "collections",
                "duplicate_mode": "update",
                "json_backup": {
                    "folders": [
                        {
                            "name": "Restored folder",
                            "bookmarks": [
                                {
                                    "url": saved["url"],
                                    "title": "Restored title",
                                    "notes": "Restored notes",
                                    "tags": ["restored", "reference"],
                                },
                                {
                                    "url": "https://json.example.test/new",
                                    "title": "New JSON bookmark",
                                    "notes": "New JSON notes",
                                    "tags": ["new JSON tag"],
                                },
                            ],
                        }
                    ]
                },
            }

            preview = client.post("/api/bookmark-import/preview", json=payload)

            self.assertEqual(preview.status_code, 200, preview.text)
            self.assertEqual(preview.json()["duplicate_mode"], "update")
            self.assertEqual(preview.json()["importable_count"], 2)
            self.assertEqual(preview.json()["duplicate_count"], 1)

            response = client.post("/api/bookmark-import/confirm", json=payload)

            self.assertEqual(response.status_code, 200, response.text)
            result = response.json()
            self.assertEqual(result["imported_count"], 1)
            self.assertEqual(result["updated_count"], 1)
            self.assertEqual(result["skipped_count"], 0)
            self.assertEqual(result["updated_clip_ids"], [saved["id"]])
            self.assertEqual(len(result["collections"]), 1)
            restored_collection = result["collections"][0]
            self.assertEqual(restored_collection["name"], "Restored folder")
            clips = {clip["id"]: clip for clip in client.get("/api/clips").json()}
            self.assertEqual(len(clips), 2)
            restored = clips[saved["id"]]
            self.assertEqual(restored["title"], "Restored title")
            self.assertEqual(restored["notes"], "Restored notes")
            self.assertEqual(set(restored["tags"]), {"restored", "reference"})
            self.assertEqual(restored["url"], saved["url"])
            self.assertEqual(
                set(restored["collection_ids"]),
                {original_collection["id"], restored_collection["id"]},
            )
            imported = clips[result["clip_ids"][0]]
            self.assertEqual(imported["title"], "New JSON bookmark")
            self.assertEqual(imported["notes"], "New JSON notes")
            self.assertEqual(imported["tags"], ["new JSON tag"])
            self.assertEqual(imported["collection_ids"], [restored_collection["id"]])


if __name__ == "__main__":
    unittest.main()
