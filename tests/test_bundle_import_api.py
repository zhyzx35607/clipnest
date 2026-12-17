"""Bundle API round trips preserve code-snippet data and reject conflicts."""

from __future__ import annotations

import json
import tempfile
import unittest
import zipfile
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from typing import Iterator

from fastapi.testclient import TestClient

from clipnest.app import create_app


@contextmanager
def _client() -> Iterator[TestClient]:
    with tempfile.TemporaryDirectory(prefix="clipnest-bundle-api-") as directory:
        app = create_app(Path(directory) / "clipnest.sqlite3")
        try:
            with TestClient(app) as client:
                yield client
        finally:
            store = getattr(app.state, "collection_store", None)
            if store is not None:
                store.close()


class BundleImportApiTests(unittest.TestCase):
    def test_export_import_preserves_code_fields_and_is_repeatable(self) -> None:
        code = "def greet(name):\n    return f'Hello, {name}'\n"
        with _client() as source_client, _client() as target_client:
            created = source_client.post(
                "/api/clips",
                json={
                    "title": "问候函数",
                    "content": code,
                    "language": "python",
                    "source_type": "code",
                    "tags": ["工具", "示例"],
                },
            )
            self.assertEqual(created.status_code, 201, created.text)
            original = created.json()
            favorite = source_client.patch(
                f"/api/clips/{original['id']}/favorite",
                json={"favorited": True},
            )
            self.assertEqual(favorite.status_code, 200, favorite.text)

            exported = source_client.post(
                "/api/bundle-export/download",
                json={"clip_ids": [original["id"]], "format": "zip"},
            )
            self.assertEqual(exported.status_code, 200, exported.text)
            with zipfile.ZipFile(BytesIO(exported.content)) as archive:
                records = json.loads(archive.read("索引.json"))["收藏内容"]
            self.assertEqual(len(records), 1)
            record = records[0]
            self.assertEqual(record["正文"], code)
            self.assertEqual(record["语言"], "python")
            self.assertCountEqual(record["标签"], ["示例", "工具"])
            self.assertTrue(record["favorited"])

            preview = target_client.post(
                "/api/bundle-import/preview?filename=snippets.zip",
                content=exported.content,
                headers={"Content-Type": "application/zip"},
            )
            self.assertEqual(preview.status_code, 200, preview.text)
            self.assertEqual(preview.json()["items"][0]["status"], "ready")

            imported = target_client.post(
                "/api/bundle-import/confirm?filename=snippets.zip",
                content=exported.content,
                headers={"Content-Type": "application/zip"},
            )
            self.assertEqual(imported.status_code, 200, imported.text)
            self.assertEqual(imported.json()["imported"], 1)
            imported_clip = target_client.get(
                f"/api/clips/{imported.json()['items'][0]['id']}"
            )
            self.assertEqual(imported_clip.status_code, 200, imported_clip.text)
            imported_data = imported_clip.json()
            self.assertEqual(imported_data["content"], code)
            self.assertEqual(imported_data["language"], "python")
            self.assertCountEqual(imported_data["tags"], ["示例", "工具"])
            self.assertTrue(imported_data["favorited"])

            repeated = target_client.post(
                "/api/bundle-import/confirm?filename=snippets.zip",
                content=exported.content,
                headers={"Content-Type": "application/zip"},
            )
            self.assertEqual(repeated.status_code, 200, repeated.text)
            self.assertEqual(repeated.json()["skipped"], 1)
            self.assertEqual(
                [clip["title"] for clip in target_client.get("/api/clips").json()],
                ["问候函数"],
            )

            conflicting_record = {**record, "正文": "different body"}
            conflict_payload = json.dumps(
                {"收藏内容": [conflicting_record]}, ensure_ascii=False
            ).encode("utf-8")
            conflict_preview = target_client.post(
                "/api/bundle-import/preview?filename=conflict.json",
                content=conflict_payload,
                headers={"Content-Type": "application/json"},
            )
            self.assertEqual(conflict_preview.status_code, 200, conflict_preview.text)
            self.assertEqual(
                conflict_preview.json()["items"][0]["status"], "conflict"
            )
            conflict_confirm = target_client.post(
                "/api/bundle-import/confirm?filename=conflict.json",
                content=conflict_payload,
                headers={"Content-Type": "application/json"},
            )
            self.assertEqual(conflict_confirm.status_code, 200, conflict_confirm.text)
            self.assertEqual(conflict_confirm.json()["conflicts"], 1)
            unchanged = target_client.get(
                f"/api/clips/{imported_data['id']}"
            ).json()
            self.assertEqual(unchanged["content"], code)
            self.assertTrue(unchanged["favorited"])


if __name__ == "__main__":
    unittest.main()
