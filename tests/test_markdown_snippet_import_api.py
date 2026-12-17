"""Markdown snippet import through the API with a real SQLite database."""

from __future__ import annotations

import tempfile
import unittest
from contextlib import contextmanager
import os
from pathlib import Path
from typing import Iterator

from fastapi.testclient import TestClient

from clipnest.app import create_app


@contextmanager
def _client() -> Iterator[TestClient]:
    temporary_root = Path(
        os.environ.get("TMPDIR", tempfile.gettempdir())
    ).expanduser().resolve()
    temporary_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=temporary_root) as directory:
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


class MarkdownSnippetImportAPITests(unittest.TestCase):
    def test_imports_fenced_code_and_persists_heading_language_and_content(self) -> None:
        content = "  print('你好')\n  print('世界')\n\n"
        markdown = f"## 问候脚本\n\n```python\n{content}```\n"

        with _client() as client:
            response = client.post(
                "/api/snippets/import-markdown", json={"markdown": markdown}
            )

            self.assertEqual(response.status_code, 200, response.text)
            result = response.json()
            self.assertEqual(result["imported_count"], 1)
            self.assertEqual(result["unrecognized"], [])
            self.assertEqual(result["unrecognized_count"], 0)
            self.assertEqual(len(result["imported"]), 1)
            self.assertEqual(result["imported"][0]["title"], "问候脚本")
            self.assertEqual(result["imported"][0]["language"], "python")
            self.assertEqual(result["imported"][0]["content"], content)

            clips_response = client.get("/api/clips")
            self.assertEqual(clips_response.status_code, 200, clips_response.text)
            clips = clips_response.json()
            self.assertEqual(len(clips), 1)
            self.assertEqual(clips[0]["source_type"], "code")
            self.assertEqual(clips[0]["title"], "问候脚本")
            self.assertEqual(clips[0]["language"], "python")
            self.assertEqual(clips[0]["content"], content)

    def test_empty_and_non_fenced_markdown_report_chinese_without_creating_clips(
        self,
    ) -> None:
        inputs = (
            ("", "内容为空"),
            ("这是一段普通文字，没有任何代码。", "未找到代码围栏"),
        )

        with _client() as client:
            for markdown, expected_message in inputs:
                with self.subTest(markdown=markdown):
                    response = client.post(
                        "/api/snippets/import-markdown",
                        json={"markdown": markdown},
                    )

                    self.assertEqual(response.status_code, 200, response.text)
                    result = response.json()
                    self.assertEqual(result["imported_count"], 0)
                    self.assertEqual(result["unrecognized_count"], 1)
                    self.assertTrue(result["unrecognized"])
                    self.assertIn(
                        expected_message,
                        " ".join(result["unrecognized"]),
                    )
                    self.assertEqual(result["imported"], [])

                    clips_response = client.get("/api/clips")
                    self.assertEqual(
                        clips_response.status_code, 200, clips_response.text
                    )
                    self.assertEqual(clips_response.json(), [])


if __name__ == "__main__":
    unittest.main()
