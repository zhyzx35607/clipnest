"""收藏批量导出的精简功能检查。"""

from __future__ import annotations

import json
import re
import tempfile
import unittest
import zipfile
from io import BytesIO
from pathlib import Path

from clipnest.bundle_export import BundleExportService
from clipnest.collections import CollectionStore
from clipnest.snippet_templates import SnippetTemplateStore


class BundleExportTests(unittest.TestCase):
    def test_filtered_clips_and_template_export_readable_markdown_json_and_zip(self) -> None:
        original_image = b"original PNG bytes"

        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "clipnest.sqlite3"
            store = CollectionStore(database)
            templates = SnippetTemplateStore(database)
            text_clip = store.create_clip(
                title="会议摘录",
                content="周五确认新版发布计划。",
                source_type="text",
                tags=["导出测试", "中文"],
                notes="负责人已确认。",
            )
            image_clip = store.create_image_clip(
                "活动海报", original_image, "image/png", "../活动海报?.png"
            )
            store.update_clip(
                image_clip["id"], "活动海报", ["导出测试", "图片"], "", None
            )
            link_clip = store.create_clip(
                url="https://example.com/article",
                title="参考文章 [草稿] * #1",
                source_type="link",
                tags=["导出测试", "参考"],
            )
            template = templates.create_template(
                "发布模板", "{{项目}}将于{{日期}}发布。", text_clip["id"]
            )
            selected_ids = [clip["id"] for clip in store.list_clips(tag="导出测试")]
            self.assertEqual(set(selected_ids), {text_clip["id"], image_clip["id"], link_clip["id"]})
            store.close()
            templates.close()

            reopened_store = CollectionStore(database)
            reopened_templates = SnippetTemplateStore(database)
            try:
                exporter = BundleExportService(reopened_store, reopened_templates)
                preview = exporter.preview(
                    selected_ids, "zip", template_ids=[template["id"]]
                )
                self.assertEqual(preview["count"], 4)
                self.assertEqual(preview["filename"], "收藏导出.zip")
                self.assertEqual(
                    {item["kind"] for item in preview["items"]},
                    {"文字", "图片", "链接", "模板"},
                )
                image_preview = next(
                    item for item in preview["items"] if item["kind"] == "图片"
                )
                self.assertEqual(
                    image_preview["archive_filename"],
                    f"图片/{image_clip['id']}-活动海报_.png",
                )

                markdown = exporter.export(selected_ids, "markdown", [template["id"]])
                markdown_text = markdown.content.decode("utf-8")
                self.assertIn("周五确认新版发布计划。", markdown_text)
                self.assertIn("https://example.com/article", markdown_text)
                self.assertIn("发布模板", markdown_text)
                self.assertRegex(markdown_text, r"- 标签：(?:导出测试、参考|参考、导出测试)")
                self.assertIn("创建时间：", markdown_text)
                self.assertIn("参考文章 \\[草稿\\] \\* \\#1", markdown_text)
                self.assertIn(
                    "来源：[https://example\\.com/article]"
                    "(<https://example.com/article>)",
                    markdown_text,
                )
                self.assertIn("### 已保存正文", markdown_text)
                self.assertIn("### 备注\n\n负责人已确认。", markdown_text)
                self.assertIn("仅保存了链接，未保存网页正文。", markdown_text)

                json_file = exporter.export(selected_ids, "json", [template["id"]])
                records = json.loads(json_file.content.decode("utf-8"))["收藏内容"]
                self.assertEqual(len(records), 4)
                image_record = next(item for item in records if item["类型"] == "图片")
                self.assertEqual(image_record["原图文件"], image_preview["archive_filename"])
                link_record = next(item for item in records if item["类型"] == "链接")
                self.assertEqual(link_record["来源"], "https://example.com/article")

                archive_file = exporter.export(selected_ids, "zip", [template["id"]])
                with zipfile.ZipFile(BytesIO(archive_file.content)) as archive:
                    self.assertIsNone(archive.testzip())
                    self.assertIn("索引.md", archive.namelist())
                    self.assertIn("索引.json", archive.namelist())
                    self.assertEqual(
                        archive.read(image_preview["archive_filename"]), original_image
                    )
                    archive_index = archive.read("索引.md").decode("utf-8")
                    self.assertIn("活动海报", archive_index)
                    self.assertIn("发布模板", archive_index)
            finally:
                reopened_store.close()
                reopened_templates.close()

    def test_markdown_preserves_selection_order_and_deduplicates_ids(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = CollectionStore(Path(directory) / "clipnest.sqlite3")
            first = store.create_clip(
                title="第一条", content="第一段", source_type="text"
            )
            second = store.create_clip(
                title="第二条", content="第二段", source_type="text"
            )
            try:
                markdown = BundleExportService(store).export(
                    [second["id"], first["id"], second["id"]], "markdown"
                ).content.decode("utf-8")
                self.assertLess(markdown.index("## 1. 第二条"), markdown.index("## 2. 第一条"))
                self.assertNotIn("## 3.", markdown)
                self.assertIn("共 2 条内容", markdown)
            finally:
                store.close()

    def test_markdown_preview_includes_ordered_item_content_and_source(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = CollectionStore(Path(directory) / "clipnest.sqlite3")
            first = store.create_clip(
                title="第一条", content="第一段", source_type="text"
            )
            second = store.create_clip(
                url="https://example.com/second",
                title="第二条",
                source_type="link",
            )
            try:
                exporter = BundleExportService(store)
                preview = exporter.preview(
                    [second["id"], first["id"], second["id"]], "markdown"
                )
                self.assertEqual(
                    [item["id"] for item in preview["items"]],
                    [second["id"], first["id"]],
                )
                self.assertEqual(preview["count"], 2)
                self.assertEqual(preview["filename"], "收藏导出.md")
                self.assertEqual(preview["items"][0]["kind"], "链接")
                self.assertEqual(preview["items"][0]["source"], "https://example.com/second")
                self.assertEqual(preview["items"][0]["content"], "")
                self.assertEqual(preview["items"][0]["url"], "https://example.com/second")
                self.assertEqual(preview["items"][1]["kind"], "文字")
                self.assertEqual(preview["items"][1]["content"], "第一段")
                self.assertEqual(preview["items"][1]["source"], "未记录来源")

                json_preview = exporter.preview([first["id"]], "json")
                self.assertNotIn("content", json_preview["items"][0])
                self.assertNotIn("url", json_preview["items"][0])
            finally:
                store.close()

    def test_markdown_identifies_raw_and_corrected_ocr(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = CollectionStore(Path(directory) / "clipnest.sqlite3")
            raw_image = store.create_image_clip("原始识别", b"raw", "image/png", "raw.png")
            corrected_image = store.create_image_clip(
                "修订识别", b"corrected", "image/png", "corrected.png"
            )
            store.update_image_text(
                raw_image["id"], raw_ocr_text="未修订的 OCR", corrected_ocr_text=""
            )
            store.update_image_text(
                corrected_image["id"],
                raw_ocr_text="原始 OCR",
            )
            store.update_image_text(
                corrected_image["id"], corrected_ocr_text="已修订的 OCR"
            )
            try:
                markdown = BundleExportService(store).export(
                    [raw_image["id"], corrected_image["id"]], "markdown"
                ).content.decode("utf-8")
                self.assertIn("### 图片文字（原始识别结果）\n\n未修订的 OCR", markdown)
                self.assertIn("### 图片文字（已修订）\n\n已修订的 OCR", markdown)
                self.assertNotIn("\n\n原始 OCR\n", markdown)
            finally:
                store.close()

    def test_markdown_explains_empty_bodies_and_summary_only_clips(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = CollectionStore(Path(directory) / "clipnest.sqlite3")
            empty_text = store.create_clip(
                title="空文字", content="临时正文", source_type="text"
            )
            store.update_clip(empty_text["id"], content="")
            empty_web = store.create_clip(
                url="https://example.com/empty", title="空网页", source_type="web"
            )
            summary_only_web = store.create_clip(
                url="https://example.com/summary",
                title="仅备注网页",
                source_type="web",
                notes="已保存的简要说明。",
            )
            empty_image = store.create_image_clip(
                "空图片文字", b"image", "image/png", "empty.png"
            )
            try:
                markdown = BundleExportService(store).export(
                    [
                        empty_text["id"],
                        empty_web["id"],
                        summary_only_web["id"],
                        empty_image["id"],
                    ],
                    "markdown",
                ).content.decode("utf-8")
                self.assertIn("### 已保存内容\n\n未保存正文。", markdown)
                self.assertIn(
                    "### 已保存内容\n\n未保存网页正文；仅保存了备注。", markdown
                )
                self.assertIn("### 备注\n\n已保存的简要说明。", markdown)
                self.assertNotIn("### 已保存正文\n\n", markdown)
            finally:
                store.close()

    def test_markdown_marks_matching_corrected_ocr_as_corrected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = CollectionStore(Path(directory) / "clipnest.sqlite3")
            image = store.create_image_clip("已修订文字", b"image", "image/png", "same.png")
            store.update_image_text(image["id"], raw_ocr_text="相同的文字")
            store.update_image_text(image["id"], corrected_ocr_text="相同的文字")
            try:
                markdown = BundleExportService(store).export(
                    [image["id"]], "markdown"
                ).content.decode("utf-8")
                self.assertIn("### 图片文字（已修订）\n\n相同的文字", markdown)
                self.assertNotIn("图片文字（原始识别结果）", markdown)
                preview = BundleExportService(store).preview([image["id"]], "markdown")
                self.assertEqual(
                    preview["items"][0]["image_text_label"], "图片文字（已修订）"
                )
            finally:
                store.close()

    def test_markdown_renders_unsafe_source_urls_as_plain_text(self) -> None:
        for url in ("javascript:alert(1)", "data:text/html,<h1>bad</h1>", "https://[bad"):
            with self.subTest(url=url):
                rendered = BundleExportService._markdown_link(url)
                self.assertNotIn("](", rendered)
                self.assertIn("alert", rendered) if "alert" in url else None

    def test_markdown_renders_code_snippets_with_language_tags_and_fenced_body(self) -> None:
        code = "print('hello')\n"
        with tempfile.TemporaryDirectory() as directory:
            store = CollectionStore(Path(directory) / "clipnest.sqlite3")
            snippet = store.create_clip(
                title="问候脚本",
                content=code,
                source_type="code",
                language="python",
                tags=["示例", "导出测试"],
            )
            try:
                markdown = BundleExportService(store).export(
                    [snippet["id"]], "markdown"
                ).content.decode("utf-8")
                self.assertIn("## 1. 问候脚本", markdown)
                self.assertIn("- 类型：代码片段", markdown)
                self.assertIn("- 语言：python", markdown)
                self.assertRegex(markdown, r"- 标签：(?:导出测试、示例|示例、导出测试)")
                self.assertIn("```python\nprint('hello')\n```", markdown)
            finally:
                store.close()

    def test_markdown_code_fence_cannot_be_closed_by_snippet_content(self) -> None:
        code = 'const marker = "```";\n```\nkept inside the snippet\n```'
        with tempfile.TemporaryDirectory() as directory:
            store = CollectionStore(Path(directory) / "clipnest.sqlite3")
            snippet = store.create_clip(
                title="含围栏的 JavaScript",
                content=code,
                source_type="code",
                language="javascript",
            )
            try:
                markdown = BundleExportService(store).export(
                    [snippet["id"]], "markdown"
                ).content.decode("utf-8")
                opening_fences = [
                    line
                    for line in markdown.splitlines()
                    if re.fullmatch(r"`{4,}javascript", line)
                ]
                self.assertEqual(len(opening_fences), 1)
                fence = opening_fences[0][: -len("javascript")]
                self.assertIn(f"{fence}javascript\n{code}\n{fence}", markdown)
            finally:
                store.close()

    def test_empty_markdown_preview_and_export(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = CollectionStore(Path(directory) / "clipnest.sqlite3")
            try:
                exporter = BundleExportService(store)
                preview = exporter.preview([], "markdown")
                self.assertEqual(preview["count"], 0)
                self.assertEqual(preview["items"], [])
                self.assertEqual(preview["filename"], "收藏导出.md")
                with self.assertRaisesRegex(ValueError, "请至少选择一条收藏内容"):
                    exporter.export([], "markdown")
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main()
