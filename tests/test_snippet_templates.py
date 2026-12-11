"""Small functional checks for reusable fill-in templates."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from clipnest.snippet_templates import (
    SnippetTemplateStore,
    extract_fields,
    fill_template,
)


class SnippetTemplateTests(unittest.TestCase):
    def test_repeated_fields_are_extracted_once_and_filled_everywhere(self) -> None:
        body = "{{姓名}}，{{项目}}已于{{日期}}发布。{{姓名}}，欢迎体验{{项目}}。"

        self.assertEqual(extract_fields(body), ["姓名", "项目", "日期"])
        self.assertEqual(
            fill_template(body, {"姓名": "林晓", "项目": "ClipNest", "日期": "12月11日"}),
            "林晓，ClipNest已于12月11日发布。林晓，欢迎体验ClipNest。",
        )

    def test_template_can_be_edited_searched_and_reopened(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "clipnest.sqlite3"
            store = SnippetTemplateStore(database)
            saved = store.create_template(
                "发布通知", "{{姓名}}，{{项目}}已发布。{{姓名}}，欢迎使用。", source_clip_id=7
            )
            edited = store.update_template(
                saved["id"], "新版通知", "{{姓名}}，{{项目}}将在{{日期}}发布。"
            )
            store.close()

            reopened = SnippetTemplateStore(database)
            try:
                result = reopened.get_template(saved["id"])
                self.assertEqual(result["name"], "新版通知")
                self.assertEqual(result["fields"], ["姓名", "项目", "日期"])
                self.assertEqual(reopened.list_templates("新版"), [result])
                self.assertEqual(
                    fill_template(
                        result["body"],
                        {"姓名": "林晓", "项目": "ClipNest", "日期": "12月11日"},
                    ),
                    "林晓，ClipNest将在12月11日发布。",
                )
            finally:
                reopened.close()


if __name__ == "__main__":
    unittest.main()
