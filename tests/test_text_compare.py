"""Functional checks for aligned text comparison."""

from __future__ import annotations

import unittest

from clipnest.text_compare import compare_text


class TextCompareTests(unittest.TestCase):
    def test_reports_line_changes_and_chinese_inline_edits(self) -> None:
        result = compare_text("标题\n旧版本已发布\n保留", "标题\n新版本已发布\n新增\n保留")

        self.assertEqual([row["kind"] for row in result["lines"]], ["equal", "replace", "insert", "equal"])
        self.assertEqual(result["lines"][1]["left_segments"], [
            {"text": "旧", "changed": True}, {"text": "版本已发布", "changed": False}
        ])
        self.assertEqual(result["lines"][1]["right_segments"], [
            {"text": "新", "changed": True}, {"text": "版本已发布", "changed": False}
        ])
        self.assertEqual(result["left"], "标题\n旧版本已发布\n保留")
        self.assertEqual(result["right"], "标题\n新版本已发布\n新增\n保留")
        self.assertEqual(result["change_count"], 2)

    def test_ignoring_whitespace_suppresses_space_only_change(self) -> None:
        result = compare_text("提示词 已准备\n完成", "提示词已准备\n  完成", ignore_whitespace=True)
        self.assertEqual(result["change_count"], 0)
        self.assertEqual(result["lines"][0]["left_text"], "提示词 已准备")
        self.assertEqual(result["lines"][0]["right_text"], "提示词已准备")


if __name__ == "__main__":
    unittest.main()
