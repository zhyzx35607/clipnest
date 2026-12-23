"""Tests for Netscape bookmark HTML export."""

from __future__ import annotations

import unittest
from html.parser import HTMLParser
import json

from clipnest.bookmark_export import (
    export_bookmark_folders,
    export_bookmarks_html,
    export_bookmarks_json,
)


class _BookmarkParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.folders: list[str] = []
        self.bookmarks: list[tuple[str | None, str]] = []
        self._heading = False
        self._link: tuple[str | None, list[str]] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "h3":
            self._heading = True
        elif tag == "a":
            self._link = (dict(attrs).get("href"), [])

    def handle_endtag(self, tag: str) -> None:
        if tag == "h3":
            self._heading = False
        elif tag == "a" and self._link is not None:
            url, title = self._link
            self.bookmarks.append((url, "".join(title)))
            self._link = None

    def handle_data(self, data: str) -> None:
        if self._heading:
            self.folders.append(data)
        if self._link is not None:
            self._link[1].append(data)


class BookmarkExportTests(unittest.TestCase):
    def test_exports_collection_folder_and_ordered_escaped_bookmarks(self) -> None:
        html, omitted_count = export_bookmarks_html(
            'Reading <& "later"',
            [
                {
                    "title": 'First <article> & "notes"',
                    "url": "https://example.com/?a=1&b=2",
                },
                {"title": "Second", "url": "http://example.org/path"},
            ],
        )

        parser = _BookmarkParser()
        parser.feed(html)
        self.assertEqual(omitted_count, 0)
        self.assertIn("<!DOCTYPE NETSCAPE-Bookmark-file-1>", html)
        self.assertEqual(parser.folders, ['Reading <& "later"'])
        self.assertEqual(
            parser.bookmarks,
            [
                ("https://example.com/?a=1&b=2", 'First <article> & "notes"'),
                ("http://example.org/path", "Second"),
            ],
        )

    def test_omits_invalid_and_non_http_urls_and_reports_count(self) -> None:
        html, omitted_count = export_bookmarks_html(
            "Links",
            [
                {"title": "Valid", "url": "https://example.com"},
                {"title": "Script", "url": "javascript:alert(1)"},
                {"title": "Relative", "url": "/relative/path"},
                {"title": "No host", "url": "https:///missing-host"},
                {"title": "Malformed", "url": "http://[invalid"},
                {"title": "Missing"},
            ],
        )

        parser = _BookmarkParser()
        parser.feed(html)
        self.assertEqual(omitted_count, 5)
        self.assertEqual(parser.bookmarks, [("https://example.com", "Valid")])

    def test_exports_nested_collection_paths_and_parseable_add_date(self) -> None:
        html, omitted_count = export_bookmark_folders(
            [
                (
                    "Parent",
                    [
                        {
                            "title": "Parent item",
                            "url": "https://example.com/parent",
                            "created_at": "not-a-date",
                        }
                    ],
                ),
                (
                    "Parent / Child",
                    [
                        {
                            "title": "Child item",
                            "url": "https://example.com/child",
                            "created_at": "2024-01-02T03:04:05Z",
                        }
                    ],
                ),
            ]
        )

        self.assertEqual(omitted_count, 0)
        self.assertIn("<DT><H3>Parent</H3>\n  <DL><p>", html)
        self.assertIn("    <DT><H3>Child</H3>\n    <DL><p>", html)
        self.assertIn('HREF="https://example.com/parent">Parent item</A>', html)
        self.assertIn(
            'HREF="https://example.com/child" ADD_DATE="1704164645">Child item</A>',
            html,
        )

    def test_exports_folder_grouped_json_and_omits_invalid_urls(self) -> None:
        content, omitted_count = export_bookmarks_json(
            "阅读与参考",
            [
                {
                    "title": "中文 <指南>",
                    "url": "https://example.com/?a=1&b=2",
                    "tags": ["阅读", "资料"],
                    "notes": "保留这段中文备注。",
                    "content": "private content",
                    "cookie": "private cookie",
                    "config": {"private": True},
                },
                {"title": "Unsupported", "url": "javascript:alert(1)"},
            ],
        )

        self.assertEqual(omitted_count, 1)
        self.assertEqual(
            json.loads(content),
            {
                "folders": [
                    {
                        "name": "阅读与参考",
                        "bookmarks": [
                            {
                                "title": "中文 <指南>",
                                "url": "https://example.com/?a=1&b=2",
                                "tags": ["阅读", "资料"],
                                "notes": "保留这段中文备注。",
                            }
                        ],
                    }
                ]
            },
        )
        self.assertIn("阅读与参考", content)

    def test_json_normalizes_mismatched_metadata_types(self) -> None:
        content, omitted_count = export_bookmarks_json(
            "Links",
            [
                {
                    "title": None,
                    "url": "https://example.com",
                    "tags": "not-a-list",
                    "notes": 42,
                },
                {
                    "title": 12,
                    "url": "https://example.org",
                    "tags": ["valid", None, 3],
                    "notes": None,
                },
            ],
        )

        self.assertEqual(omitted_count, 0)
        self.assertEqual(
            json.loads(content),
            {
                "folders": [
                    {
                        "name": "Links",
                        "bookmarks": [
                            {
                                "title": "",
                                "url": "https://example.com",
                                "tags": [],
                                "notes": "42",
                            },
                            {
                                "title": "12",
                                "url": "https://example.org",
                                "tags": ["valid"],
                                "notes": "",
                            },
                        ],
                    }
                ]
            },
        )


if __name__ == "__main__":
    unittest.main()
