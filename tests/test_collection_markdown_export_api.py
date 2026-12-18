"""Collection Markdown export endpoint checks."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from urllib.parse import quote

from fastapi.testclient import TestClient

from clipnest.app import create_app


class CollectionMarkdownExportAPITests(unittest.TestCase):
    def test_download_is_utf8_attachment_in_collection_order_without_mutation(self) -> None:
        collection_name = "阅读计划 Markdown"
        with tempfile.TemporaryDirectory() as directory:
            app = create_app(Path(directory) / "clipnest.sqlite3")
            try:
                with TestClient(app) as client:
                    collection_response = client.post(
                        "/api/collections", json={"name": collection_name}
                    )
                    self.assertEqual(collection_response.status_code, 201)
                    collection = collection_response.json()

                    clip_ids = []
                    for title, content, tags in (
                        ("第一条正文", "第一段中文内容。", ["重点", "稍后阅读"]),
                        ("第二条正文", "第二段中文内容。", ["代码", "摘录"]),
                    ):
                        response = client.post(
                            "/api/clips",
                            json={
                                "title": title,
                                "content": content,
                                "tags": tags,
                                "source_type": "text",
                                "collection_id": collection["id"],
                            },
                        )
                        self.assertEqual(response.status_code, 201, response.text)
                        clip_ids.append(response.json()["id"])

                    reorder_response = client.put(
                        f"/api/collections/{collection['id']}/clips/order",
                        json={"clip_ids": list(reversed(clip_ids))},
                    )
                    self.assertEqual(reorder_response.status_code, 200)

                    before_response = client.get(
                        "/api/clips", params={"collection": collection["id"]}
                    )
                    self.assertEqual(before_response.status_code, 200)
                    before_clips = before_response.json()

                    response = client.get(
                        f"/api/collections/{collection['id']}/markdown"
                    )

                    after_response = client.get(
                        "/api/clips", params={"collection": collection["id"]}
                    )
                    self.assertEqual(after_response.status_code, 200)
                    self.assertEqual(after_response.json(), before_clips)

                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(
                    response.headers["content-type"],
                    "text/markdown; charset=utf-8",
                )
                self.assertEqual(
                    response.headers["content-disposition"],
                    "attachment; filename*=UTF-8''"
                    f"{quote(collection_name + '.md', safe='')}",
                )
                markdown = response.content.decode("utf-8")
                self.assertLess(
                    markdown.index("## 1. 第二条正文"),
                    markdown.index("## 2. 第一条正文"),
                )
                for expected in (
                    "第二段中文内容。",
                    "第一段中文内容。",
                    "代码",
                    "摘录",
                    "重点",
                    "稍后阅读",
                ):
                    self.assertIn(expected, markdown)
            finally:
                store = getattr(app.state, "collection_store", None)
                if store is not None:
                    store.close()

    def test_download_selected_items_keeps_collection_order_and_rejects_foreign_ids(
        self,
    ) -> None:
        collection_name = "精选阅读 Markdown"
        with tempfile.TemporaryDirectory() as directory:
            app = create_app(Path(directory) / "clipnest.sqlite3")
            try:
                with TestClient(app) as client:
                    collection = client.post(
                        "/api/collections", json={"name": collection_name}
                    ).json()
                    foreign_collection = client.post(
                        "/api/collections", json={"name": "其他收藏集"}
                    ).json()

                    clip_ids = {}
                    for collection_id, title, url, content, notes in (
                        (
                            collection["id"],
                            "第一条 [选中] *标题*.",
                            "https://example.test/first_(draft)?tag=one&source=reader",
                            "第一条正文\n原样 *不转义*",
                            "第一条备注 *保持原样*",
                        ),
                        (
                            collection["id"],
                            "未选中内容 SECRET",
                            "https://example.test/unselected-secret",
                            "UNSELECTED_BODY_SECRET",
                            "UNSELECTED_NOTE_SECRET",
                        ),
                        (
                            collection["id"],
                            "第二条 #选中",
                            "https://example.test/second-selected",
                            "第二条正文",
                            "第二条备注",
                        ),
                        (
                            foreign_collection["id"],
                            "外部内容 SECRET",
                            "https://example.test/foreign-secret",
                            "FOREIGN_BODY_SECRET",
                            "FOREIGN_NOTE_SECRET",
                        ),
                    ):
                        response = client.post(
                            "/api/clips",
                            json={
                                "title": title,
                                "url": url,
                                "content": content,
                                "notes": notes,
                                "source_type": "link",
                                "collection_id": collection_id,
                            },
                        )
                        self.assertEqual(response.status_code, 201, response.text)
                        clip_ids[title] = response.json()["id"]

                    before_clips_response = client.get(
                        "/api/clips", params={"collection": collection["id"]}
                    )
                    self.assertEqual(
                        before_clips_response.status_code,
                        200,
                        before_clips_response.text,
                    )
                    before_clips = before_clips_response.json()

                    response = client.get(
                        f"/api/collections/{collection['id']}/markdown",
                        params=[
                            ("clip_ids", str(clip_ids["第二条 #选中"])),
                            ("clip_ids", str(clip_ids["第一条 [选中] *标题*."])),
                            ("clip_ids", str(clip_ids["第二条 #选中"])),
                        ],
                    )
                    foreign_response = client.get(
                        f"/api/collections/{collection['id']}/markdown",
                        params=[
                            ("clip_ids", str(clip_ids["第一条 [选中] *标题*."])),
                            ("clip_ids", str(clip_ids["外部内容 SECRET"])),
                        ],
                    )

                    after_clips_response = client.get(
                        "/api/clips", params={"collection": collection["id"]}
                    )
                    self.assertEqual(
                        after_clips_response.status_code,
                        200,
                        after_clips_response.text,
                    )
                    after_clips = after_clips_response.json()

                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(
                    response.headers["content-type"],
                    "text/markdown; charset=utf-8",
                )
                self.assertEqual(
                    response.headers["content-disposition"],
                    "attachment; filename*=UTF-8''"
                    f"{quote(collection_name + '.md', safe='')}",
                )
                markdown = response.content.decode("utf-8")
                self.assertEqual(
                    [line for line in markdown.splitlines() if line.startswith("## ")],
                    [
                        r"## 1. 第一条 \[选中\] \*标题\*\.",
                        r"## 2. 第二条 \#选中",
                    ],
                )
                self.assertIn("共 2 条内容", markdown)
                self.assertIn(
                    "[https://example\\.test/first\\_\\(draft\\)?tag=one&source=reader]"
                    "(<https://example.test/first_(draft)?tag=one&source=reader>)",
                    markdown,
                )
                self.assertIn("### 已保存正文\n\n第一条正文\n原样 *不转义*", markdown)
                self.assertIn("### 备注\n\n第一条备注 *保持原样*", markdown)
                self.assertIn("### 已保存正文\n\n第二条正文", markdown)
                self.assertIn("### 备注\n\n第二条备注", markdown)
                for excluded_value in (
                    "未选中内容 SECRET",
                    "unselected-secret",
                    "UNSELECTED_BODY_SECRET",
                    "UNSELECTED_NOTE_SECRET",
                ):
                    with self.subTest(excluded_value=excluded_value):
                        self.assertNotIn(excluded_value, markdown)
                self.assertEqual(foreign_response.status_code, 422)
                self.assertIn("不属于该收藏集", foreign_response.json()["detail"])
                self.assertEqual(after_clips, before_clips)
            finally:
                store = getattr(app.state, "collection_store", None)
                if store is not None:
                    store.close()

    def test_empty_collection_returns_chinese_422_and_missing_collection_is_404(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            app = create_app(Path(directory) / "clipnest.sqlite3")
            try:
                with TestClient(app) as client:
                    collection_response = client.post(
                        "/api/collections", json={"name": "空收藏集"}
                    )
                    collection_id = collection_response.json()["id"]

                    empty_response = client.get(
                        f"/api/collections/{collection_id}/markdown"
                    )
                    missing_response = client.get(
                        "/api/collections/999999/markdown"
                    )

                self.assertEqual(empty_response.status_code, 422)
                self.assertEqual(
                    empty_response.json()["detail"],
                    "该收藏集没有可导出的内容",
                )
                self.assertEqual(missing_response.status_code, 404)
                self.assertEqual(missing_response.json()["detail"], "找不到收藏集")
            finally:
                store = getattr(app.state, "collection_store", None)
                if store is not None:
                    store.close()
