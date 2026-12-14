"""Archive state and filtering behavior through the clips API."""

from __future__ import annotations

import tempfile
import sqlite3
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


class ArchiveFilterApiTests(unittest.TestCase):
    def test_existing_database_migrates_clips_as_unarchived(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "legacy.sqlite3"
            with sqlite3.connect(database_path) as connection:
                connection.execute(
                    "CREATE TABLE clips ("
                    "id INTEGER PRIMARY KEY, url TEXT NOT NULL DEFAULT '', "
                    "title TEXT NOT NULL, source_domain TEXT NOT NULL, "
                    "created_at TEXT NOT NULL)"
                )
                connection.execute(
                    "INSERT INTO clips (id, url, title, source_domain, created_at) "
                    "VALUES (1, 'https://example.test/legacy', '旧剪藏', 'example.test', "
                    "'2026-01-01T00:00:00+00:00')"
                )

            store = CollectionStore(database_path)
            try:
                clips = store.list_clips()
                self.assertEqual(len(clips), 1)
                self.assertIs(clips[0]["archived"], False)
            finally:
                store.close()

    def test_clips_expose_archive_state_and_can_be_archived_and_restored_in_bulk(
        self,
    ) -> None:
        with _client() as client:
            clip_ids = []
            for index in range(2):
                response = client.post(
                    "/api/clips",
                    json={
                        "url": f"https://example.test/archive-state-{index}",
                        "title": f"Archive state {index}",
                    },
                )
                self.assertEqual(response.status_code, 201, response.text)
                clip = response.json()
                self.assertIs(clip["archived"], False)
                clip_ids.append(clip["id"])

            listed = client.get("/api/clips", params={"archived": "unarchived"})
            self.assertEqual(listed.status_code, 200, listed.text)
            self.assertEqual(
                {clip["id"] for clip in listed.json()}, set(clip_ids)
            )
            self.assertTrue(all(clip["archived"] is False for clip in listed.json()))

            archive_response = client.post(
                "/api/clips/archive",
                json={"clip_ids": clip_ids, "archived": True},
            )
            self.assertEqual(archive_response.status_code, 200, archive_response.text)
            archived_batch = archive_response.json()
            self.assertEqual(archived_batch["success_count"], 2)
            self.assertEqual(archived_batch["failure_count"], 0)
            self.assertEqual(len(archived_batch["results"]), 2)
            self.assertTrue(
                all(result["status"] == "success" for result in archived_batch["results"])
            )

            archived = client.get("/api/clips", params={"archived": "archived"})
            self.assertEqual(archived.status_code, 200, archived.text)
            self.assertEqual({clip["id"] for clip in archived.json()}, set(clip_ids))
            self.assertTrue(all(clip["archived"] is True for clip in archived.json()))

            unarchive_response = client.post(
                "/api/clips/archive",
                json={"clip_ids": clip_ids, "archived": False},
            )
            self.assertEqual(
                unarchive_response.status_code, 200, unarchive_response.text
            )
            unarchived_batch = unarchive_response.json()
            self.assertEqual(unarchived_batch["success_count"], 2)
            self.assertEqual(unarchived_batch["failure_count"], 0)
            self.assertEqual(len(unarchived_batch["results"]), 2)
            self.assertTrue(
                all(result["status"] == "success" for result in unarchived_batch["results"])
            )

            restored = client.get("/api/clips", params={"archived": "unarchived"})
            self.assertEqual(restored.status_code, 200, restored.text)
            self.assertEqual({clip["id"] for clip in restored.json()}, set(clip_ids))
            self.assertTrue(all(clip["archived"] is False for clip in restored.json()))

    def test_archive_filter_combines_with_search_and_existing_tag_filter(self) -> None:
        with _client() as client:
            clips = {}
            for key, title, tags, archived in (
                ("target", "ORBIT archive target", ["research"], True),
                ("wrong_title", "Unrelated archived note", ["research"], True),
                ("wrong_tag", "ORBIT archived note", ["personal"], True),
                ("active", "ORBIT active target", ["research"], False),
            ):
                created = client.post(
                    "/api/clips",
                    json={
                        "url": f"https://example.test/archive-filter-{key}",
                        "title": title,
                        "tags": tags,
                    },
                )
                self.assertEqual(created.status_code, 201, created.text)
                clip = created.json()
                clips[key] = clip
                if archived:
                    archive_response = client.post(
                        "/api/clips/archive",
                        json={"clip_ids": [clip["id"]], "archived": True},
                    )
                    self.assertEqual(
                        archive_response.status_code, 200, archive_response.text
                    )

            response = client.get(
                "/api/clips",
                params={"archived": "archived", "q": "ORBIT", "tag": "research"},
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(
                [clip["id"] for clip in response.json()], [clips["target"]["id"]]
            )

    def test_empty_archive_selection_returns_chinese_bad_request(self) -> None:
        with _client() as client:
            response = client.post(
                "/api/clips/archive", json={"clip_ids": [], "archived": True}
            )

            self.assertEqual(response.status_code, 400, response.text)
            self.assertRegex(response.text, r"[\u4e00-\u9fff]")

    def test_rearchiving_and_missing_clip_are_counted_as_failures(self) -> None:
        with _client() as client:
            created = client.post(
                "/api/clips",
                json={
                    "url": "https://example.test/repeated-archive",
                    "title": "Repeated archive",
                },
            )
            self.assertEqual(created.status_code, 201, created.text)
            clip_id = created.json()["id"]

            first_archive = client.post(
                "/api/clips/archive",
                json={"clip_ids": [clip_id], "archived": True},
            )
            self.assertEqual(first_archive.status_code, 200, first_archive.text)
            self.assertEqual(first_archive.json()["success_count"], 1)

            response = client.post(
                "/api/clips/archive",
                json={"clip_ids": [clip_id, 999999999], "archived": True},
            )
            self.assertEqual(response.status_code, 200, response.text)
            result = response.json()
            self.assertEqual(result["success_count"], 0)
            self.assertEqual(result["failure_count"], 2)
            self.assertEqual(len(result["results"]), 2)
            self.assertTrue(
                all(item["status"] == "failed" for item in result["results"])
            )


if __name__ == "__main__":
    unittest.main()
