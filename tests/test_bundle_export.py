"""收藏批量导出的精简功能检查。"""

from __future__ import annotations

import json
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
            )
            image_clip = store.create_image_clip(
                "活动海报", original_image, "image/png", "../活动海报?.png"
            )
            store.update_clip(
                image_clip["id"], "活动海报", ["导出测试", "图片"], "", None
            )
            link_clip = store.create_clip(
                url="https://example.com/article",
                title="参考文章",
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
                self.assertIn("来源：https://example.com/article", markdown_text)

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


if __name__ == "__main__":
    unittest.main()
