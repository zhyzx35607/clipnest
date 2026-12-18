"""Quoted phrase search behavior for saved clips."""

from __future__ import annotations

import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator
from unittest.mock import patch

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


class QuotedSearchTests(unittest.TestCase):
    def test_quoted_search_reports_title_content_and_tag_sources(self) -> None:
        with _client() as client:
            title_clip = client.post(
                "/api/clips",
                json={
                    "url": "https://example.test/title-only",
                    "title": "Title-only phrase",
                    "content": "A separately saved body with different text.",
                    "source_type": "web",
                },
            )
            self.assertEqual(title_clip.status_code, 201, title_clip.text)
            title_clip = title_clip.json()
            body_text = "Opening text contains body-only phrase near the end."
            body_clip = client.post(
                "/api/clips",
                json={
                    "title": "Body result",
                    "content": body_text,
                    "source_type": "text",
                },
            )
            self.assertEqual(body_clip.status_code, 201, body_clip.text)
            body_clip = body_clip.json()
            tag_clip = client.post(
                "/api/clips",
                json={
                    "url": "https://example.test/tag-only",
                    "title": "Tag result",
                    "tags": ["tag-only phrase"],
                },
            )
            self.assertEqual(tag_clip.status_code, 201, tag_clip.text)
            tag_clip = tag_clip.json()

            title_results = client.get(
                "/api/clips", params={"q": '"Title-only phrase"'}
            ).json()
            body_results = client.get(
                "/api/clips", params={"q": "“body-only phrase”"}
            ).json()
            tag_results = client.get(
                "/api/clips", params={"q": '"tag-only phrase"'}
            ).json()

        self.assertEqual([item["id"] for item in title_results], [title_clip["id"]])
        self.assertEqual(title_results[0]["match_sources"], ["title"])
        self.assertIsNone(title_results[0]["match_target"])
        self.assertTrue(title_results[0]["match_body_available"])
        self.assertEqual(title_results[0]["match_phrase"], "Title-only phrase")

        self.assertEqual([item["id"] for item in body_results], [body_clip["id"]])
        body_match = body_results[0]
        self.assertEqual(body_match["match_sources"], ["content"])
        self.assertEqual(body_match["match_target"], "content")
        self.assertEqual(body_match["match_phrase"], "body-only phrase")
        self.assertEqual(body_match["match_offset"], body_text.index("body-only phrase"))
        self.assertIn("body-only phrase", body_match["match_excerpt"])
        self.assertEqual(
            body_match["match_hits"],
            [
                {
                    "offset": body_text.index("body-only phrase"),
                    "excerpt": body_match["match_excerpt"],
                }
            ],
        )

        self.assertEqual([item["id"] for item in tag_results], [tag_clip["id"]])
        self.assertEqual(tag_results[0]["match_sources"], ["tags"])
        self.assertIsNone(tag_results[0]["match_target"])
        self.assertFalse(tag_results[0]["match_body_available"])

    def test_quoted_phrase_treats_like_wildcards_literally(self) -> None:
        with _client() as client:
            exact_text = "The literal code is A_B%C in this note."
            exact_response = client.post(
                "/api/clips",
                json={"title": "Exact", "content": exact_text, "source_type": "text"},
            )
            self.assertEqual(exact_response.status_code, 201, exact_response.text)
            exact = exact_response.json()
            wildcard_decoy_response = client.post(
                "/api/clips",
                json={
                    "title": "Wildcard decoy",
                    "content": "The similar code is AxByC in this note.",
                    "source_type": "text",
                },
            )
            self.assertEqual(
                wildcard_decoy_response.status_code,
                201,
                wildcard_decoy_response.text,
            )
            wildcard_decoy = wildcard_decoy_response.json()

            response = client.get("/api/clips", params={"q": "“A_B%C”"})

        self.assertEqual(response.status_code, 200, response.text)
        results = response.json()
        self.assertEqual([item["id"] for item in results], [exact["id"]])
        self.assertNotIn(wildcard_decoy["id"], [item["id"] for item in results])
        self.assertEqual(results[0]["match_phrase"], "A_B%C")

    def test_search_includes_saved_offline_snapshot_body(self) -> None:
        snapshot_text = "Saved for later with offline archive phrase inside."
        with _client() as client:
            clip_response = client.post(
                "/api/clips",
                json={
                    "url": "https://example.test/offline",
                    "title": "Offline page",
                    "source_type": "web",
                },
            )
            self.assertEqual(clip_response.status_code, 201, clip_response.text)
            clip = clip_response.json()

            with patch(
                "clipnest.offline_snapshots.store.fetch_page",
                return_value={
                    "url": "https://example.test/offline",
                    "title": "Offline page",
                    "content": snapshot_text,
                },
            ):
                save_response = client.post(f"/api/clips/{clip['id']}/snapshot")

            self.assertEqual(save_response.status_code, 200, save_response.text)
            response = client.get(
                "/api/clips", params={"q": "“offline archive phrase”"}
            )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([item["id"] for item in response.json()], [clip["id"]])
        match = response.json()[0]
        self.assertEqual(match["match_sources"], ["snapshot"])
        self.assertEqual(match["match_target"], "snapshot")
        self.assertEqual(match["match_phrase"], "offline archive phrase")
        self.assertEqual(match["match_offset"], snapshot_text.index("offline archive phrase"))
        self.assertIn("offline archive phrase", match["match_excerpt"])
        self.assertEqual(
            match["match_hits"],
            [
                {
                    "offset": snapshot_text.index("offline archive phrase"),
                    "excerpt": match["match_excerpt"],
                }
            ],
        )

    def test_match_hits_cover_chinese_body_occurrences_and_keep_compatibility(self) -> None:
        prefix = "中文内容😀" * 30
        middle = "段落和说明。" * 24
        segment = f"{prefix} NeedLe {middle} needle {middle}结尾。"
        body_text = segment * 3
        first_segment_offsets = [segment.index("NeedLe"), segment.index("needle")]
        expected_offsets = [
            segment_index * len(segment) + offset
            for segment_index in range(3)
            for offset in first_segment_offsets
        ]
        first_offset = expected_offsets[0]

        with _client() as client:
            clip_response = client.post(
                "/api/clips",
                json={
                    "title": "Repeated terms",
                    "content": body_text,
                    "source_type": "text",
                },
            )
            self.assertEqual(clip_response.status_code, 201, clip_response.text)
            clip = clip_response.json()
            response = client.get("/api/clips", params={"q": '"NEEDLE"'})

        self.assertEqual(response.status_code, 200, response.text)
        match = response.json()[0]
        self.assertEqual(match["id"], clip["id"])
        self.assertEqual(
            [hit["offset"] for hit in match["match_hits"]],
            expected_offsets,
        )
        self.assertEqual(match["match_offset"], first_offset)
        self.assertEqual(match["match_excerpt"], match["match_hits"][0]["excerpt"])
        self.assertIn("NeedLe", match["match_hits"][0]["excerpt"])
        self.assertIn("needle", match["match_hits"][1]["excerpt"])
        self.assertNotEqual(
            match["match_hits"][0]["excerpt"], match["match_hits"][1]["excerpt"]
        )

    def test_chinese_multiple_hits_preserve_html_like_text_and_no_match_is_empty(
        self,
    ) -> None:
        phrase = "敏感词定位"
        html_like = '<img src=x onerror="window.__clipnestHitXss=1">'
        content = f"前缀 {html_like} {phrase} 中间 {phrase} 后缀"
        expected_offsets = [
            content.index(phrase),
            content.index(phrase, content.index(phrase) + 1),
        ]

        with _client() as client:
            clip_response = client.post(
                "/api/clips",
                json={
                    "title": "中文安全搜索",
                    "content": content,
                    "source_type": "text",
                },
            )
            self.assertEqual(clip_response.status_code, 201, clip_response.text)
            clip = clip_response.json()

            response = client.get("/api/clips", params={"q": f'“{phrase}”'})
            no_match_response = client.get(
                "/api/clips", params={"q": "“不存在的中文命中”"}
            )

        self.assertEqual(response.status_code, 200, response.text)
        results = response.json()
        self.assertEqual([item["id"] for item in results], [clip["id"]])
        match = results[0]
        self.assertEqual(match["content"], content)
        self.assertEqual(match["match_target"], "content")
        self.assertEqual(match["match_phrase"], phrase)
        self.assertEqual(match["match_offset"], expected_offsets[0])
        self.assertEqual(
            [hit["offset"] for hit in match["match_hits"]], expected_offsets
        )
        self.assertEqual(match["match_excerpt"], content)
        self.assertEqual(
            [hit["excerpt"] for hit in match["match_hits"]], [content, content]
        )
        self.assertIn(html_like, match["match_excerpt"])

        self.assertEqual(no_match_response.status_code, 200, no_match_response.text)
        self.assertEqual(no_match_response.json(), [])

    def test_match_hits_use_only_the_selected_body_source(self) -> None:
        content_text = "Content has selected phrase twice: phrase, phrase."
        snapshot_text = "Snapshot also has selected phrase twice: phrase, phrase."
        with _client() as client:
            clip_response = client.post(
                "/api/clips",
                json={
                    "url": "https://example.test/content-and-snapshot",
                    "title": "Both bodies",
                    "content": content_text,
                    "source_type": "web",
                },
            )
            self.assertEqual(clip_response.status_code, 201, clip_response.text)
            clip = clip_response.json()
            with patch(
                "clipnest.offline_snapshots.store.fetch_page",
                return_value={
                    "url": "https://example.test/content-and-snapshot",
                    "title": "Both bodies",
                    "content": snapshot_text,
                },
            ):
                save_response = client.post(f"/api/clips/{clip['id']}/snapshot")
            self.assertEqual(save_response.status_code, 200, save_response.text)
            response = client.get("/api/clips", params={"q": '"phrase"'})

        self.assertEqual(response.status_code, 200, response.text)
        match = response.json()[0]
        self.assertEqual(match["match_target"], "content")
        self.assertEqual(
            [hit["offset"] for hit in match["match_hits"]],
            [
                content_text.index("phrase"),
                content_text.index("phrase", content_text.index("phrase") + 1),
                content_text.index(
                    "phrase",
                    content_text.index(
                        "phrase", content_text.index("phrase") + 1
                    )
                    + 1,
                ),
            ],
        )
        self.assertTrue(
            all("Content has selected" in hit["excerpt"] for hit in match["match_hits"])
        )
        self.assertTrue(
            all("Snapshot also" not in hit["excerpt"] for hit in match["match_hits"])
        )

    def test_editing_title_tags_and_content_updates_search_results(self) -> None:
        with _client() as client:
            clip = client.post(
                "/api/clips",
                json={
                    "url": "https://example.test/edited-metadata",
                    "title": "Before edit title",
                    "tags": ["old search tag"],
                    "content": "Old searchable body.",
                    "source_type": "web",
                },
            )
            self.assertEqual(clip.status_code, 201, clip.text)
            clip = clip.json()

            before = client.get(
                "/api/clips", params={"q": '"old search tag"'}
            ).json()
            update_response = client.patch(
                f"/api/clips/{clip['id']}",
                json={
                    "title": "After edit title",
                    "tags": ["new search tag"],
                    "content": "Updated searchable body.",
                },
            )
            old_results = client.get(
                "/api/clips", params={"q": '"old search tag"'}
            ).json()
            old_title_results = client.get(
                "/api/clips", params={"q": '"Before edit title"'}
            ).json()
            old_content_results = client.get(
                "/api/clips", params={"q": '"Old searchable body"'}
            ).json()
            new_results = client.get(
                "/api/clips", params={"q": '"new search tag"'}
            ).json()
            new_title_results = client.get(
                "/api/clips", params={"q": '"After edit title"'}
            ).json()
            new_content_results = client.get(
                "/api/clips", params={"q": '"Updated searchable body"'}
            ).json()

        self.assertEqual([item["id"] for item in before], [clip["id"]])
        self.assertEqual(update_response.status_code, 200, update_response.text)
        self.assertEqual(old_results, [])
        self.assertEqual(old_title_results, [])
        self.assertEqual(old_content_results, [])
        self.assertEqual([item["id"] for item in new_results], [clip["id"]])
        self.assertEqual(new_results[0]["match_sources"], ["tags"])
        self.assertEqual([item["id"] for item in new_title_results], [clip["id"]])
        self.assertEqual(new_title_results[0]["match_sources"], ["title"])
        self.assertEqual(
            [item["id"] for item in new_content_results], [clip["id"]]
        )
        content_match = new_content_results[0]
        self.assertEqual(content_match["match_sources"], ["content"])
        self.assertEqual(content_match["match_target"], "content")
        self.assertEqual(
            content_match["match_offset"], "Updated searchable body.".index("Updated")
        )


if __name__ == "__main__":
    unittest.main()
