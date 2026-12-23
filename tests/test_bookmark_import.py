"""Browser bookmark import parsing and persistence checks."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from clipnest.app import create_app
from clipnest.bookmark_import import (
    BookmarkRecord,
    parse_bookmark_entries,
    parse_bookmark_json_entries,
    parse_bookmarks,
)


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


class BookmarkImportParserTests(unittest.TestCase):
    def test_parses_folder_grouped_json_bookmarks_and_preserves_metadata(self) -> None:
        source = b'''{"folders":[{"name":"Reading & Notes","bookmarks":[{"title":"A guide","url":"https://docs.example.test/guide","tags":["reading","reference"],"notes":"Keep this note."},{"title":"Unsafe","url":"javascript:alert(1)","tags":[],"notes":""}]}]}'''

        self.assertEqual(
            parse_bookmark_json_entries(source),
            [
                BookmarkRecord(
                    "A guide",
                    "https://docs.example.test/guide",
                    ("Reading & Notes",),
                    "Keep this note.",
                    True,
                    ("reading", "reference"),
                ),
                BookmarkRecord(
                    "Unsafe",
                    "javascript:alert(1)",
                    ("Reading & Notes",),
                    tags=(),
                    valid=False,
                ),
            ],
        )

    def test_json_bookmark_metadata_defaults_when_optional_fields_are_missing(
        self,
    ) -> None:
        records = parse_bookmark_json_entries(
            '{"folders":[{"name":"Links","bookmarks":[{"title":"Example","url":"https://example.test"}]}]}'
        )

        self.assertEqual(
            records,
            [BookmarkRecord("Example", "https://example.test", ("Links",))],
        )

    def test_json_bookmark_parser_reports_malformed_json_and_root_shapes(self) -> None:
        for source in ("{", "[]", '{"bookmarks":[]}'):
            with self.subTest(source=source):
                with self.assertRaisesRegex(ValueError, "Bookmark JSON"):
                    parse_bookmark_json_entries(source)

    def test_parses_nested_folders_and_normalizes_bookmark_text(self) -> None:
        source = b"\xef\xbb\xbf" + b"""<!DOCTYPE NETSCAPE-Bookmark-file-1>
<DL><p>
  <DT><A HREF="https://root.example.test/" TITLE=" Root fallback "></A>
  <DT><H3> Research &amp; Notes </H3>
  <DL><p>
    <DT><H3> 2026 </H3>
    <DL><p>
      <DT><A HREF="https://deep.example.test/"> Deep <B>bookmark</B> title </A>
    </DL><p>
  </DL><p>
</DL><p>
"""

        self.assertEqual(
            parse_bookmarks(source),
            [
                BookmarkRecord("Root fallback", "https://root.example.test/", ()),
                BookmarkRecord(
                    "Deep bookmark title",
                    "https://deep.example.test/",
                    ("Research & Notes", "2026"),
                ),
            ],
        )

    def test_ignores_unsafe_and_malformed_bookmark_urls(self) -> None:
        source = """<DL><p>
          <DT><A HREF="https://valid.example.test/path">Valid</A>
          <DT><A HREF="javascript:alert(1)">Script</A>
          <DT><A HREF="ftp://files.example.test/archive">FTP</A>
          <DT><A HREF="https:///missing-host">Missing host</A>
          <DT><A HREF="https://user:secret@example.test/">Credentials</A>
          <DT><A HREF="https://[invalid">Malformed</A>
        </DL><p>"""

        self.assertEqual(
            parse_bookmarks(source),
            [
                BookmarkRecord(
                    "Valid", "https://valid.example.test/path", ()
                )
            ],
        )

    def test_retains_invalid_entries_for_preview_classification(self) -> None:
        records = parse_bookmark_entries(
            """<DL><p>
              <DT><A HREF="javascript:alert(1)">Unsafe</A>
              <DT><A>Missing URL</A>
            </DL><p>"""
        )

        self.assertEqual(
            [record.title for record in records], ["Unsafe", "Missing URL"]
        )
        self.assertEqual([record.valid for record in records], [False, False])


class BookmarkImportTests(unittest.TestCase):
    def test_collection_import_with_blank_later_folder_is_atomic(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            app = create_app(Path(directory) / "clipnest.sqlite3")
            try:
                with TestClient(app) as client:
                    first_collection_response = client.post(
                        "/api/collections", json={"name": "Existing Collection"}
                    )
                    self.assertEqual(
                        first_collection_response.status_code,
                        201,
                        first_collection_response.text,
                    )
                    first_collection_id = first_collection_response.json()["id"]
                    second_collection_response = client.post(
                        "/api/collections", json={"name": "Another Collection"}
                    )
                    self.assertEqual(
                        second_collection_response.status_code,
                        201,
                        second_collection_response.text,
                    )
                    second_collection_id = second_collection_response.json()["id"]

                    existing_clip_response = client.post(
                        "/api/clips",
                        json={
                            "url": "https://existing.example.test/saved",
                            "title": "Existing saved clip",
                            "tags": ["preserve-me"],
                            "collection_id": first_collection_id,
                        },
                    )
                    self.assertEqual(
                        existing_clip_response.status_code,
                        201,
                        existing_clip_response.text,
                    )
                    existing_clip_id = existing_clip_response.json()["id"]
                    add_second_association = client.put(
                        f"/api/collections/{second_collection_id}/clips/{existing_clip_id}"
                    )
                    self.assertEqual(
                        add_second_association.status_code,
                        200,
                        add_second_association.text,
                    )

                    clips_before = client.get("/api/clips").json()
                    collections_before = client.get("/api/collections").json()
                    payload = {
                        "folder_mode": "collections",
                        "json_backup": {
                            "folders": [
                                {
                                    "name": "New Import Folder",
                                    "bookmarks": [
                                        {
                                            "title": "First imported clip",
                                            "url": "https://import.example.test/first",
                                        }
                                    ],
                                },
                                {
                                    "name": "   ",
                                    "bookmarks": [
                                        {
                                            "title": "Invalid-folder clip",
                                            "url": "https://import.example.test/invalid-folder",
                                        }
                                    ],
                                },
                            ]
                        },
                    }

                    response = client.post(
                        "/api/bookmark-import/confirm", json=payload
                    )

                    self.assertEqual(response.status_code, 422, response.text)
                    self.assertIn("收藏集名称不能为空", response.json()["detail"])
                    clips_after = client.get("/api/clips").json()
                    collections_after = client.get("/api/collections").json()
                    self.assertFalse(
                        any(
                            clip["url"] == "https://import.example.test/first"
                            for clip in clips_after
                        ),
                        "the first bookmark must be rolled back when a later folder is invalid",
                    )
                    self.assertEqual(clips_after, clips_before)
                    self.assertEqual(
                        collections_after, collections_before
                    )
            finally:
                store = getattr(app.state, "collection_store", None)
                if store is not None:
                    store.close()

    def test_preview_classifies_invalid_bookmarks_without_making_them_importable(
        self,
    ) -> None:
        source = """<DL><p>
          <DT><A HREF="https://valid.example.test/">Valid</A>
          <DT><A HREF="javascript:alert(1)">Unsafe</A>
          <DT><A HREF="https://[invalid">Malformed</A>
        </DL><p>"""
        with tempfile.TemporaryDirectory() as directory:
            app = create_app(Path(directory) / "clipnest.sqlite3")
            try:
                with TestClient(app) as client:
                    response = client.post(
                        "/api/bookmark-import/preview", json={"html": source}
                    )

                    self.assertEqual(response.status_code, 200, response.text)
                    preview = response.json()
                    self.assertEqual(preview["valid_count"], 1)
                    self.assertEqual(preview["invalid_count"], 2)
                    self.assertEqual(preview["total_count"], 3)
                    self.assertEqual(preview["importable_count"], 1)
                    self.assertEqual(preview["duplicate_count"], 0)
                    self.assertEqual(
                        [bookmark["title"] for bookmark in preview["bookmarks"]],
                        ["Valid"],
                    )
                    self.assertEqual(
                        [
                            bookmark["title"]
                            for bookmark in preview["invalid_bookmarks"]
                        ],
                        ["Unsafe", "Malformed"],
                    )
                    self.assertTrue(
                        all(
                            bookmark["valid"] is False
                            for bookmark in preview["invalid_bookmarks"]
                        )
                    )
            finally:
                store = getattr(app.state, "collection_store", None)
                if store is not None:
                    store.close()

    def test_update_mode_updates_existing_clip_and_folder_on_repeated_confirm(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            app = create_app(Path(directory) / "clipnest.sqlite3")
            try:
                with TestClient(app) as client:
                    existing_response = client.post(
                        "/api/clips",
                        json={
                            "url": "https://existing.example.test/guide",
                            "title": "Old title",
                            "tags": ["old tag"],
                            "source_type": "link",
                        },
                    )
                    self.assertEqual(existing_response.status_code, 201)
                    existing_id = existing_response.json()["id"]
                    payload = {
                        "html": """<DL><p>
                          <DT><H3>Imported Folder</H3><DL><p>
                            <DT><A HREF="https://existing.example.test/guide">New title</A>
                          </DL><p>
                        </DL><p>""",
                        "folder_mode": "collections",
                        "duplicate_mode": "update",
                    }

                    preview_response = client.post(
                        "/api/bookmark-import/preview", json=payload
                    )
                    self.assertEqual(
                        preview_response.status_code, 200, preview_response.text
                    )
                    preview = preview_response.json()
                    self.assertEqual(preview["duplicate_mode"], "update")
                    self.assertEqual(preview["duplicate_count"], 1)
                    self.assertEqual(preview["importable_count"], 1)
                    self.assertTrue(preview["bookmarks"][0]["duplicate"])

                    for _ in range(2):
                        confirm_response = client.post(
                            "/api/bookmark-import/confirm", json=payload
                        )
                        self.assertEqual(
                            confirm_response.status_code,
                            200,
                            confirm_response.text,
                        )
                        confirmation = confirm_response.json()
                        self.assertEqual(confirmation["imported_count"], 0)
                        self.assertEqual(confirmation["updated_count"], 1)
                        self.assertEqual(confirmation["skipped_count"], 0)

                    clips = client.get("/api/clips").json()
                    self.assertEqual(len(clips), 1)
                    self.assertEqual(clips[0]["id"], existing_id)
                    self.assertEqual(clips[0]["title"], "New title")
                    collections = client.get("/api/collections").json()
                    imported_collection = next(
                        collection
                        for collection in collections
                        if collection["name"] == "Imported Folder"
                    )
                    self.assertIn(
                        imported_collection["id"], clips[0]["collection_ids"]
                    )
            finally:
                store = getattr(app.state, "collection_store", None)
                if store is not None:
                    store.close()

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
                    self.assertEqual(preview["importable_count"], 2)
                    self.assertEqual(preview["duplicate_count"], 2)
                    self.assertEqual(preview["folder_mode"], "collections")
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
