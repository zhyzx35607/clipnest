"""Browser bookmark import parsing and persistence checks."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from clipnest.app import create_app


BOOKMARK_HTML = """<!DOCTYPE NETSCAPE-Bookmark-file-1>
<META HTTP-EQUIV="Content-Type" CONTENT="text/html; charset=UTF-8">
<TITLE>Bookmarks</TITLE>
<H1>Bookmarks</H1>
<DL><p>
    <DT><H3 ADD_DATE="1700000000">工程</H3>
    <DL><p>
        <DT><H3 ADD_DATE="1700000002">构建工具</H3>
        <DL><p>
            <DT><A HREF="https://docs.example.test/packaging">离线打包手册 PKG-CHK-7831</A>
        </DL><p>
        <DT><A HREF="https://existing.example.test/guide">已收藏的指南</A>
    </DL><p>
    <DT><H3 ADD_DATE="1700000001">阅读</H3>
    <DL><p>
        <DT><A HREF="https://papers.example.test/indexing">索引设计读书笔记 IDX-NOTE-2468</A>
        <DT><A HREF="https://docs.example.test/packaging">重复的离线打包手册</A>
    </DL><p>
</DL><p>
"""

TAG_BOOKMARK_HTML = """<!DOCTYPE NETSCAPE-Bookmark-file-1>
<DL><p>
    <DT><H3>工程</H3>
    <DL><p>
        <DT><H3>构建工具</H3>
        <DL><p>
            <DT><A HREF="https://tags.example.test/build">构建工具索引 BUILD-TAG-1357</A>
        </DL><p>
    </DL><p>
</DL><p>
"""


class BookmarkImportTests(unittest.TestCase):
    def test_preview_deduplicates_and_confirm_preserves_folders_and_search(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            app = create_app(Path(directory) / "clipnest.sqlite3")
            try:
                with TestClient(app) as client:
                    existing_response = client.post(
                        "/api/clips",
                        json={
                            "url": "https://existing.example.test/guide",
                            "title": "已收藏的指南",
                            "source_type": "link",
                        },
                    )
                    self.assertEqual(existing_response.status_code, 201)
                    existing_id = existing_response.json()["id"]

                    collection_payload = {
                        "html": BOOKMARK_HTML,
                        "folder_mode": "collections",
                    }
                    preview_response = client.post(
                        "/api/bookmark-import/preview", json=collection_payload
                    )
                    self.assertEqual(
                        preview_response.status_code, 200, preview_response.text
                    )
                    preview = preview_response.json()
                    self.assertEqual(preview["count"], 4)
                    self.assertEqual(preview["duplicate_count"], 2)
                    records = {}
                    for record in preview["bookmarks"]:
                        records.setdefault(record["url"], []).append(record)
                    self.assertEqual(
                        records["https://docs.example.test/packaging"][0]["folders"],
                        ["工程", "构建工具"],
                    )
                    self.assertFalse(
                        records["https://docs.example.test/packaging"][0]["duplicate"]
                    )
                    self.assertTrue(
                        records["https://docs.example.test/packaging"][1]["duplicate"]
                    )
                    self.assertTrue(
                        records["https://existing.example.test/guide"][0]["duplicate"]
                    )

                    confirm_response = client.post(
                        "/api/bookmark-import/confirm", json=collection_payload
                    )
                    self.assertEqual(
                        confirm_response.status_code, 200, confirm_response.text
                    )
                    confirmation = confirm_response.json()
                    self.assertEqual(confirmation["imported_count"], 2)
                    self.assertEqual(confirmation["skipped_count"], 2)
                    self.assertEqual(len(confirmation["clip_ids"]), 2)
                    self.assertIn(
                        "工程 / 构建工具",
                        [
                            collection["name"]
                            for collection in confirmation["collections"]
                        ],
                    )

                    repeated_confirm = client.post(
                        "/api/bookmark-import/confirm", json=collection_payload
                    )
                    self.assertEqual(
                        repeated_confirm.status_code, 200, repeated_confirm.text
                    )
                    self.assertEqual(repeated_confirm.json()["imported_count"], 0)
                    self.assertEqual(repeated_confirm.json()["skipped_count"], 4)

                    collections = {
                        collection["name"]: collection
                        for collection in client.get("/api/collections").json()
                    }
                    self.assertIn("工程 / 构建工具", collections)
                    self.assertIn("阅读", collections)

                    engineering_clips = client.get(
                        "/api/clips",
                        params={
                            "collection": collections["工程 / 构建工具"]["id"]
                        },
                    )
                    self.assertEqual(engineering_clips.status_code, 200)
                    engineering = engineering_clips.json()
                    imported = next(
                        clip
                        for clip in engineering
                        if clip["url"] == "https://docs.example.test/packaging"
                    )
                    self.assertNotEqual(imported["id"], existing_id)
                    self.assertEqual(imported["title"], "离线打包手册 PKG-CHK-7831")

                    reading_clips = client.get(
                        "/api/clips",
                        params={"collection": collections["阅读"]["id"]},
                    ).json()
                    self.assertEqual(len(reading_clips), 1)
                    self.assertEqual(
                        reading_clips[0]["url"],
                        "https://papers.example.test/indexing",
                    )

                    search_response = client.get(
                        "/api/clips", params={"q": "IDX-NOTE-2468"}
                    )
                    self.assertEqual(search_response.status_code, 200)
                    self.assertEqual(
                        [clip["url"] for clip in search_response.json()],
                        ["https://papers.example.test/indexing"],
                    )

                    tag_payload = {"html": TAG_BOOKMARK_HTML, "folder_mode": "tags"}
                    tag_confirm = client.post(
                        "/api/bookmark-import/confirm", json=tag_payload
                    )
                    self.assertEqual(tag_confirm.status_code, 200, tag_confirm.text)
                    tag_clips = client.get(
                        "/api/clips", params={"q": "BUILD-TAG-1357"}
                    ).json()
                    self.assertEqual(len(tag_clips), 1)
                    self.assertIn("工程 / 构建工具", tag_clips[0]["tags"])

                    all_clips = client.get("/api/clips").json()
                    self.assertEqual(len(all_clips), 4)
                    self.assertEqual(
                        sum(
                            clip["url"] == "https://existing.example.test/guide"
                            for clip in all_clips
                        ),
                        1,
                    )
            finally:
                store = getattr(app.state, "collection_store", None)
                if store is not None:
                    store.close()


if __name__ == "__main__":
    unittest.main()
