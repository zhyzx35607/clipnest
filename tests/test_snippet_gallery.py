"""Checks for the standalone, offline snippet gallery renderer."""

from __future__ import annotations

import unittest
import tempfile
from contextlib import contextmanager
from html import escape
from pathlib import Path
from typing import Iterator

from fastapi.testclient import TestClient

from clipnest.app import create_app

from clipnest.snippet_gallery import render_snippet_gallery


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


class SnippetGalleryTests(unittest.TestCase):
    def test_gallery_renders_title_language_and_code_content(self) -> None:
        page = render_snippet_gallery(
            [
                {
                    "title": "快速排序",
                    "language": "Python",
                    "content": "def sort_items(items):\n    return sorted(items)",
                }
            ]
        )

        self.assertIn("快速排序", page)
        self.assertIn("Python", page)
        self.assertIn("def sort_items(items):", page)
        self.assertIn("return sorted(items)", page)

    def test_gallery_escapes_html_in_title_language_and_code(self) -> None:
        clip = {
            "title": "A <tag> & B",
            "language": "C++ <draft>",
            "content": 'if (left < right && right > 0) return "<safe>";',
        }

        page = render_snippet_gallery([clip])

        for value in clip.values():
            self.assertIn(escape(value), page)

    def test_gallery_has_copy_button_and_inline_clipboard_fallback(self) -> None:
        page = render_snippet_gallery(
            [{"title": "Example", "language": "text", "content": "copy me"}]
        )

        self.assertIn("<button", page.lower())
        self.assertIn("复制", page)
        self.assertIn("<script", page.lower())
        self.assertIn("navigator.clipboard", page)
        self.assertIn("execCommand", page)

    def test_empty_gallery_shows_simplified_chinese_message(self) -> None:
        page = render_snippet_gallery([])

        self.assertIn("暂无代码片段", page)

    def test_download_api_exports_selected_code_snippets_as_html(self) -> None:
        with _client() as client:
            first = client.post(
                "/api/clips",
                json={
                    "title": "第二个片段",
                    "content": 'print("SECOND_GALLERY_SNIPPET")',
                    "language": "python",
                    "source_type": "code",
                },
            ).json()
            second = client.post(
                "/api/clips",
                json={
                    "title": "普通文字剪藏",
                    "content": "NOT_A_CODE_SNIPPET",
                    "source_type": "text",
                },
            ).json()
            third = client.post(
                "/api/clips",
                json={
                    "title": "第一个片段",
                    "content": 'print("FIRST_GALLERY_SNIPPET")',
                    "language": "python",
                    "source_type": "code",
                },
            ).json()

            response = client.post(
                "/api/snippet-gallery/download",
                json={"clip_ids": [third["id"], second["id"], first["id"], third["id"]]},
            )

            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.headers["content-type"], "text/html; charset=utf-8")
            self.assertIn("attachment; filename=snippet-gallery.html", response.headers["content-disposition"])
            page = response.content.decode("utf-8")
            self.assertLess(page.index("第一个片段"), page.index("第二个片段"))
            self.assertIn("python", page)
            self.assertIn("FIRST_GALLERY_SNIPPET", page)
            self.assertIn("SECOND_GALLERY_SNIPPET", page)
            self.assertNotIn("NOT_A_CODE_SNIPPET", page)
            self.assertNotIn('src="http', page)
            self.assertNotIn('href="http', page)

    def test_download_api_returns_empty_gallery_for_no_matching_ids(self) -> None:
        with _client() as client:
            response = client.post("/api/snippet-gallery/download", json={"clip_ids": []})

            self.assertEqual(response.status_code, 200, response.text)
            self.assertIn("暂无代码片段", response.text)


if __name__ == "__main__":
    unittest.main()
