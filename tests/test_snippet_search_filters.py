"""Language and combined filters for code snippets through the real API."""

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
            store = getattr(app.state, "collection_store", None)
            if store is not None:
                store.close()


class SnippetSearchFilterTests(unittest.TestCase):
    def test_language_filter_is_case_insensitive_and_exact(self) -> None:
        with _client() as client:
            matching_response = client.post(
                "/api/clips",
                json={
                    "title": "Python helper",
                    "source_type": "code",
                    "language": "Python",
                    "content": "def greet():\n    return 'hello'\n",
                },
            )
            self.assertEqual(
                matching_response.status_code, 201, matching_response.text
            )
            matching_id = matching_response.json()["id"]

            prefix_response = client.post(
                "/api/clips",
                json={
                    "title": "Python extension helper",
                    "source_type": "code",
                    "language": "python-extra",
                    "content": "print('not an exact language match')",
                },
            )
            self.assertEqual(prefix_response.status_code, 201, prefix_response.text)

            other_language_response = client.post(
                "/api/clips",
                json={
                    "title": "JavaScript helper",
                    "source_type": "code",
                    "language": "JavaScript",
                    "content": "function greet() { return 'hello'; }",
                },
            )
            self.assertEqual(
                other_language_response.status_code,
                201,
                other_language_response.text,
            )

            text_with_language_response = client.post(
                "/api/clips",
                json={
                    "title": "Python note",
                    "source_type": "text",
                    "language": "Python",
                    "content": "This is a plain-text clip with language metadata.",
                },
            )
            self.assertEqual(
                text_with_language_response.status_code,
                201,
                text_with_language_response.text,
            )

            response = client.get("/api/clips", params={"language": "pYtHoN"})

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([clip["id"] for clip in response.json()], [matching_id])

    def test_language_snippet_query_and_multiple_tags_combine_with_and(self) -> None:
        content = (
            "def parse(value):\n"
            "    prefix_context = 'before_context'\n"
            "    return 'parse_marker_42' + 'after_context'\n"
        )
        with _client() as client:
            target_response = client.post(
                "/api/clips",
                json={
                    "title": "Reusable parser",
                    "source_type": "code",
                    "language": "Python",
                    "content": content,
                    "tags": ["utility", "backend"],
                },
            )
            self.assertEqual(target_response.status_code, 201, target_response.text)
            target = target_response.json()

            decoys = (
                {
                    "title": "Only utility tag",
                    "source_type": "code",
                    "language": "Python",
                    "content": content,
                    "tags": ["utility"],
                },
                {
                    "title": "Only backend tag",
                    "source_type": "code",
                    "language": "Python",
                    "content": content,
                    "tags": ["backend"],
                },
                {
                    "title": "Different language",
                    "source_type": "code",
                    "language": "JavaScript",
                    "content": content,
                    "tags": ["utility", "backend"],
                },
                {
                    "title": "Plain text with language metadata",
                    "source_type": "text",
                    "language": "Python",
                    "content": content,
                    "tags": ["utility", "backend"],
                },
                {
                    "title": "Different snippet body",
                    "source_type": "code",
                    "language": "Python",
                    "content": "def other(value):\n    return value\n",
                    "tags": ["utility", "backend"],
                },
            )
            for payload in decoys:
                response = client.post("/api/clips", json=payload)
                self.assertEqual(response.status_code, 201, response.text)

            response = client.get(
                "/api/clips",
                params=[
                    ("language", "pYtHoN"),
                    ("snippet_q", '"parse_marker_42"'),
                    ("tags", "utility"),
                    ("tags", "backend"),
                ],
            )
            self.assertEqual(response.status_code, 200, response.text)
            results = response.json()
            self.assertEqual([clip["id"] for clip in results], [target["id"]])
            self.assertEqual(results[0]["match_target"], "content")
            self.assertEqual(results[0]["match_phrase"], "parse_marker_42")
            self.assertIn("before_context", results[0]["match_excerpt"])
            self.assertIn("parse_marker_42", results[0]["match_excerpt"])
            self.assertIn("after_context", results[0]["match_excerpt"])

            detail_response = client.get(f"/api/clips/{target['id']}")
            self.assertEqual(detail_response.status_code, 200, detail_response.text)
            detail = detail_response.json()
            self.assertEqual(detail["source_type"], "code")
            self.assertEqual(detail["language"], "Python")
            self.assertEqual(detail["content"], content)
            self.assertCountEqual(detail["tags"], ["utility", "backend"])


if __name__ == "__main__":
    unittest.main()
