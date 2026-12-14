"""Markdown bundle export through the API with a real SQLite database."""

from __future__ import annotations

import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from fastapi.testclient import TestClient

from clipnest.app import create_app


@contextmanager
def _client() -> Iterator[TestClient]:
    with tempfile.TemporaryDirectory() as directory:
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


class MarkdownExportAPITests(unittest.TestCase):
    def test_filtered_selected_clips_download_as_markdown_without_mutation(self) -> None:
        with _client() as client:
            payloads = {
                "special": {
                    "title": "中文 #计划 [草稿] *终稿*.",
                    "url": "https://example.test/article?tag=one&source=reader",
                    "content": "正文包含中文内容。",
                    "notes": "EXPORT-MARKER；备注保留中文及 *原样* 标记。",
                    "source_type": "link",
                },
                "second": {
                    "title": "第二条中文笔记",
                    "url": "https://example.test/second",
                    "content": "第二段正文。",
                    "notes": "EXPORT-MARKER；第二条备注。",
                    "source_type": "link",
                },
                "unselected": {
                    "title": "未选中的匹配项",
                    "url": "https://example.test/unselected-secret",
                    "notes": "EXPORT-MARKER；unselected-note-secret",
                    "source_type": "link",
                },
                "archived": {
                    "title": "已归档匹配项",
                    "url": "https://example.test/archived-secret",
                    "notes": "EXPORT-MARKER；archived-note-secret",
                    "source_type": "link",
                },
                "nonmatching": {
                    "title": "FILTER-MISMATCH-SECRET",
                    "url": "https://example.test/nonmatching-secret",
                    "notes": "没有检索标记。",
                    "source_type": "link",
                },
            }
            clips = {}
            for name, payload in payloads.items():
                response = client.post("/api/clips", json=payload)
                self.assertEqual(response.status_code, 201, response.text)
                clips[name] = response.json()

            archive_response = client.post(
                "/api/clips/archive",
                json={"clip_ids": [clips["archived"]["id"]], "archived": True},
            )
            self.assertEqual(archive_response.status_code, 200, archive_response.text)

            before_export_response = client.get("/api/clips")
            self.assertEqual(
                before_export_response.status_code, 200, before_export_response.text
            )

            filtered_response = client.get(
                "/api/clips",
                params={"q": "EXPORT-MARKER", "archived": "unarchived"},
            )
            self.assertEqual(filtered_response.status_code, 200, filtered_response.text)
            filtered_clips = filtered_response.json()
            self.assertCountEqual(
                [clip["id"] for clip in filtered_clips],
                [
                    clips["special"]["id"],
                    clips["second"]["id"],
                    clips["unselected"]["id"],
                ],
            )

            archived_response = client.get(
                "/api/clips",
                params={"q": "EXPORT-MARKER", "archived": "archived"},
            )
            self.assertEqual(archived_response.status_code, 200, archived_response.text)
            self.assertEqual(
                [clip["id"] for clip in archived_response.json()],
                [clips["archived"]["id"]],
            )

            selected_ids = {clips["special"]["id"], clips["second"]["id"]}
            selected_clips = [
                clip for clip in filtered_clips if clip["id"] in selected_ids
            ]
            self.assertEqual({clip["id"] for clip in selected_clips}, selected_ids)
            self.assertEqual(len(selected_clips), 2)

            download_response = client.post(
                "/api/bundle-export/download",
                json={
                    "clip_ids": [clip["id"] for clip in selected_clips],
                    "format": "markdown",
                },
            )
            self.assertEqual(download_response.status_code, 200, download_response.text)
            self.assertEqual(
                download_response.headers["content-type"],
                "text/markdown; charset=utf-8",
            )
            markdown = download_response.content.decode("utf-8")
            self.assertIn("# 收藏内容导出", markdown)
            self.assertIn("共 2 条内容", markdown)

            for position, clip in enumerate(selected_clips, start=1):
                with self.subTest(clip_id=clip["id"]):
                    expected_title = (
                        r"中文 \#计划 \[草稿\] \*终稿\*\."
                        if clip["id"] == clips["special"]["id"]
                        else "第二条中文笔记"
                    )
                    self.assertIn(f"## {position}. {expected_title}", markdown)
                    expected_url_label = clip["url"].replace(".", r"\.")
                    self.assertIn(
                        f"- 来源：[{expected_url_label}](<{clip['url']}>)", markdown
                    )
                    escaped_created_at = (
                        clip["created_at"].replace("-", r"\-").replace(".", r"\.")
                    )
                    self.assertIn(
                        f"- 创建时间：{escaped_created_at}", markdown
                    )
                    self.assertIn(
                        f"### 已保存正文\n\n{clip['content']}", markdown
                    )
                    self.assertIn(f"### 备注\n\n{clip['notes']}", markdown)

            for excluded_value in (
                "未选中的匹配项",
                "unselected-secret",
                "unselected-note-secret",
                "已归档匹配项",
                "archived-secret",
                "archived-note-secret",
                "FILTER-MISMATCH-SECRET",
                "nonmatching-secret",
            ):
                with self.subTest(excluded_value=excluded_value):
                    self.assertNotIn(excluded_value, markdown)

            empty_results_response = client.get(
                "/api/clips",
                params={"q": "NO-SUCH-CLIP-MARKER", "archived": "unarchived"},
            )
            self.assertEqual(
                empty_results_response.status_code, 200, empty_results_response.text
            )
            self.assertEqual(empty_results_response.json(), [])
            empty_download_response = client.post(
                "/api/bundle-export/download",
                json={
                    "clip_ids": [clip["id"] for clip in empty_results_response.json()],
                    "format": "markdown",
                },
            )
            self.assertEqual(empty_download_response.status_code, 422)
            self.assertEqual(
                empty_download_response.json()["detail"], "请至少选择一条收藏内容"
            )

            after_export_response = client.get("/api/clips")
            self.assertEqual(after_export_response.status_code, 200, after_export_response.text)
            self.assertEqual(
                after_export_response.json(), before_export_response.json()
            )


if __name__ == "__main__":
    unittest.main()
