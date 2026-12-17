"""Code snippet bundle imports through the API."""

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
    with tempfile.TemporaryDirectory(prefix="clipnest-bundle-import-") as directory:
        app = create_app(Path(directory) / "clipnest.sqlite3")
        try:
            with TestClient(app) as client:
                yield client
        finally:
            template_store = getattr(app.state, "snippet_template_store", None)
            if template_store is not None:
                template_store.close()
            store = getattr(app.state, "collection_store", None)
            if store is not None:
                store.close()


class BundleImportTests(unittest.TestCase):
    def test_all_snippets_export_selects_the_code_library_for_preview_and_download(
        self,
    ) -> None:
        with _client() as client:
            snippets = []
            for title, content, language in (
                ("First helper", "print('first')\n", "python"),
                ("Second helper", "SELECT 2;\n", "sql"),
            ):
                created = client.post(
                    "/api/clips",
                    json={
                        "title": title,
                        "source_type": "code",
                        "content": content,
                        "language": language,
                        "tags": ["library"],
                        "send_to_inbox": False,
                    },
                )
                self.assertEqual(created.status_code, 201, created.text)
                snippets.append(created.json())

            text_clip = client.post(
                "/api/clips",
                json={
                    "title": "Ordinary note",
                    "source_type": "text",
                    "content": "not a code snippet",
                    "send_to_inbox": False,
                },
            )
            self.assertEqual(text_clip.status_code, 201, text_clip.text)

            legacy_snippet = client.post(
                "/api/clips",
                json={
                    "title": "Legacy helper",
                    "source_type": "code",
                    "content": "legacy()\n",
                    "language": "python",
                    "tags": ["library"],
                    "send_to_inbox": False,
                },
            )
            self.assertEqual(legacy_snippet.status_code, 201, legacy_snippet.text)
            store = client.app.state.collection_store
            with store._connection:
                store._connection.execute(
                    "UPDATE clips SET source_type = 'code_snippet' WHERE id = ?",
                    (legacy_snippet.json()["id"],),
                )

            template_response = client.post(
                "/api/templates",
                json={"name": "Unrelated template", "body": "Use {{value}}"},
            )
            self.assertEqual(
                template_response.status_code, 201, template_response.text
            )
            template = template_response.json()

            favorite_response = client.patch(
                f"/api/clips/{snippets[0]['id']}/favorite",
                json={"favorited": True},
            )
            self.assertEqual(favorite_response.status_code, 200, favorite_response.text)

            preview = client.post(
                "/api/bundle-export/preview",
                json={
                    "all_snippets": True,
                    "format": "zip",
                    "clip_ids": [text_clip.json()["id"]],
                    "tags": ["no-matching-tag"],
                    "template_ids": [template["id"]],
                },
            )
            self.assertEqual(preview.status_code, 200, preview.text)
            self.assertEqual(preview.json()["count"], 3)
            self.assertEqual(
                {item["title"] for item in preview.json()["items"]},
                {"First helper", "Second helper", "Legacy helper"},
            )

            exported = client.post(
                "/api/bundle-export/download",
                json={
                    "all_snippets": True,
                    "format": "zip",
                    "clip_ids": [text_clip.json()["id"]],
                    "tags": ["no-matching-tag"],
                    "template_ids": [template["id"]],
                },
            )
            self.assertEqual(exported.status_code, 200, exported.text)
            with zipfile.ZipFile(BytesIO(exported.content)) as archive:
                index = json.loads(archive.read("索引.json").decode("utf-8"))
            records = index["收藏内容"]
            self.assertEqual(len(records), preview.json()["count"])
            self.assertEqual(
                {record["标题"] for record in records},
                {"First helper", "Second helper", "Legacy helper"},
            )
            first_record = next(
                record for record in records if record["标题"] == "First helper"
            )
            self.assertTrue(first_record["favorited"])

            json_export = client.post(
                "/api/bundle-export/download",
                json={
                    "all_snippets": True,
                    "format": "json",
                    "clip_ids": [text_clip.json()["id"]],
                    "tags": ["no-matching-tag"],
                    "template_ids": [template["id"]],
                },
            )
            self.assertEqual(json_export.status_code, 200, json_export.text)
            json_records = json.loads(json_export.content.decode("utf-8"))["收藏内容"]
            self.assertEqual(len(json_records), preview.json()["count"])
            self.assertEqual(
                {record["标题"] for record in json_records},
                {"First helper", "Second helper", "Legacy helper"},
            )

    def test_import_preview_reports_duplicate_conflict_and_unsupported_counts(self) -> None:
        record = {
            "bundle_id": "b4f3a91a-52a7-4f58-a35a-1a5eea11438f",
            "类型": "代码片段",
            "标题": "Preview helper",
            "标签": ["preview"],
            "正文": "print('first')\n",
            "语言": "python",
        }
        conflict = {**record, "正文": "print('changed')\n"}
        unsupported = {
            "类型": "网页",
            "标题": "Unsupported bookmark",
            "链接": "https://example.com/unsupported",
        }
        bundle = json.dumps(
            {"收藏内容": [record, record, conflict, unsupported]},
            ensure_ascii=False,
        ).encode("utf-8")

        with _client() as client:
            preview = client.post(
                "/api/bundle-import/preview?filename=preview.json",
                content=bundle,
                headers={"content-type": "application/json"},
            )

        self.assertEqual(preview.status_code, 200, preview.text)
        result = preview.json()
        self.assertEqual(result["count"], 4)
        self.assertEqual(result["new_count"], 1)
        self.assertEqual(result["duplicate_count"], 1)
        self.assertEqual(result["conflict_count"], 1)
        self.assertEqual(result["unsupported_count"], 1)
        self.assertEqual(
            [item["status"] for item in result["items"]],
            ["ready", "skipped", "conflict", "unsupported"],
        )

    def test_zip_export_round_trips_code_snippets_between_libraries(self) -> None:
        snippet = {
            "title": "Release helper",
            "source_type": "code",
            "content": 'def release():\n    return "READY"\n',
            "language": "python",
            "tags": ["release", "automation"],
            "url": "https://example.com/snippets/release",
            "notes": "Validated against staging.",
            "send_to_inbox": False,
        }

        with _client() as source, _client() as destination:
            created = source.post("/api/clips", json=snippet)
            self.assertEqual(created.status_code, 201, created.text)
            source_clip_id = created.json()["id"]
            favorited = source.patch(
                f"/api/clips/{source_clip_id}/favorite", json={"favorited": True}
            )
            self.assertEqual(favorited.status_code, 200, favorited.text)
            original = source.get(f"/api/clips/{source_clip_id}").json()

            exported = source.post(
                "/api/bundle-export/download",
                json={"clip_ids": [original["id"]], "format": "zip"},
            )
            self.assertEqual(exported.status_code, 200, exported.text)
            with zipfile.ZipFile(BytesIO(exported.content)) as archive:
                self.assertIsNone(archive.testzip())
                self.assertIn("索引.json", archive.namelist())
                index = json.loads(archive.read("索引.json").decode("utf-8"))
                self.assertEqual(index["收藏内容"][0]["正文"], snippet["content"])
                self.assertTrue(index["收藏内容"][0]["favorited"])
                code_filename = index["收藏内容"][0]["代码文件"]
                self.assertEqual(
                    archive.read(code_filename).decode("utf-8"), snippet["content"]
                )

            preview = destination.post(
                "/api/bundle-import/preview?filename=snippets.zip",
                content=exported.content,
                headers={"content-type": "application/zip"},
            )
            self.assertEqual(preview.status_code, 200, preview.text)
            self.assertEqual(
                preview.json()["items"],
                [{"title": snippet["title"], "status": "ready"}],
            )
            self.assertEqual(destination.get("/api/clips").json(), [])

            imported = destination.post(
                "/api/bundle-import/confirm?filename=snippets.zip",
                content=exported.content,
                headers={"content-type": "application/zip"},
            )
            self.assertEqual(imported.status_code, 200, imported.text)
            self.assertEqual(imported.json()["imported"], 1)
            self.assertEqual(imported.json()["skipped"], 0)
            self.assertEqual(imported.json()["conflicts"], 0)
            self.assertEqual(imported.json()["unsupported"], 0)

            restored = destination.get("/api/clips").json()
            self.assertEqual(len(restored), 1)
            restored_clip = restored[0]
            for field in (
                "title",
                "content",
                "language",
                "url",
                "notes",
                "bundle_id",
            ):
                self.assertEqual(restored_clip[field], original[field], field)
            self.assertEqual(set(restored_clip["tags"]), set(snippet["tags"]))
            self.assertEqual(restored_clip["source_type"], "code")
            self.assertTrue(restored_clip["favorited"])

            repeated = destination.post(
                "/api/bundle-import/confirm?filename=snippets.zip",
                content=exported.content,
                headers={"content-type": "application/zip"},
            )
            self.assertEqual(repeated.status_code, 200, repeated.text)
            self.assertEqual(repeated.json()["imported"], 0)
            self.assertEqual(repeated.json()["skipped"], 1)
            self.assertEqual(len(destination.get("/api/clips").json()), 1)

    def test_legacy_json_without_bundle_ids_skips_repeated_records(self) -> None:
        legacy_record = {
            "类型": "代码片段",
            "标题": "Legacy helper",
            "标签": ["legacy", "python"],
            "链接": "https://example.com/legacy-helper",
            "正文": "print('stable identity')\n",
            "备注": "From an older export.",
            "语言": "python",
        }
        legacy_json = json.dumps(
            {"收藏内容": [legacy_record, legacy_record]}, ensure_ascii=False
        ).encode("utf-8")

        with _client() as client:
            preview = client.post(
                "/api/bundle-import/preview?filename=legacy.json",
                content=legacy_json,
                headers={"content-type": "application/json"},
            )
            self.assertEqual(preview.status_code, 200, preview.text)
            self.assertEqual(
                [item["status"] for item in preview.json()["items"]],
                ["ready", "skipped"],
            )

            imported = client.post(
                "/api/bundle-import/confirm?filename=legacy.json",
                content=legacy_json,
                headers={"content-type": "application/json"},
            )
            self.assertEqual(imported.status_code, 200, imported.text)
            result = imported.json()
            self.assertEqual(result["imported"], 1)
            self.assertEqual(result["skipped"], 1)
            self.assertEqual(result["conflicts"], 0)
            self.assertEqual(result["unsupported"], 0)

            clips = client.get("/api/clips").json()
            self.assertEqual(len(clips), 1)
            self.assertTrue(clips[0]["bundle_id"])
            self.assertEqual(clips[0]["title"], legacy_record["标题"])

            repeated_preview = client.post(
                "/api/bundle-import/preview?filename=legacy.json",
                content=legacy_json,
                headers={"content-type": "application/json"},
            )
            self.assertEqual(repeated_preview.status_code, 200, repeated_preview.text)
            self.assertEqual(repeated_preview.json()["count"], 2)
            self.assertEqual(
                [item["status"] for item in repeated_preview.json()["items"]],
                ["skipped", "skipped"],
            )

            repeated = client.post(
                "/api/bundle-import/confirm?filename=legacy.json",
                content=legacy_json,
                headers={"content-type": "application/json"},
            )
            self.assertEqual(repeated.status_code, 200, repeated.text)
            self.assertEqual(repeated.json()["imported"], 0)
            self.assertEqual(repeated.json()["skipped"], 2)
            self.assertEqual(len(client.get("/api/clips").json()), 1)


if __name__ == "__main__":
    unittest.main()
