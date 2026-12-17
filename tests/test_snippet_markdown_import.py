"""Checks for importing Markdown fenced code blocks."""

from __future__ import annotations

import unittest

from clipnest.snippet_markdown_import import import_markdown_snippets


class _RecordingStore:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def create_clip(self, **values: object) -> dict[str, object]:
        self.calls.append(values)
        return {"id": len(self.calls), **values}


class SnippetMarkdownImportTests(unittest.TestCase):
    def test_imports_code_with_heading_language_and_exact_content(self) -> None:
        store = _RecordingStore()
        markdown = (
            "## 问候脚本\n\n"
            "```python\n"
            "  print('hello')\n"
            "\n"
            "```\n\n"
            "### 未指定语言\n"
            "~~~\n"
            " echo ready \n"
            "~~~\n"
        )

        result = import_markdown_snippets(markdown, store)  # type: ignore[arg-type]

        self.assertEqual(result["imported_count"], 2)
        self.assertEqual(result["unrecognized_count"], 0)
        self.assertEqual(
            store.calls,
            [
                {
                    "source_type": "code",
                    "title": "问候脚本",
                    "content": "  print('hello')\n\n",
                    "language": "python",
                },
                {
                    "source_type": "code",
                    "title": "未指定语言",
                    "content": " echo ready \n",
                    "language": None,
                },
            ],
        )
        self.assertEqual(result["imported"], [dict(id=1, **store.calls[0]), dict(id=2, **store.calls[1])])

    def test_empty_and_non_fenced_markdown_return_chinese_diagnostics(self) -> None:
        for markdown in ("", " \n\t", "只是普通文本，没有围栏。"):
            with self.subTest(markdown=markdown):
                store = _RecordingStore()
                result = import_markdown_snippets(markdown, store)  # type: ignore[arg-type]

                self.assertEqual(result["imported_count"], 0)
                self.assertEqual(result["unrecognized_count"], 1)
                self.assertTrue(str(result["unrecognized"][0]))  # type: ignore[index]
                self.assertEqual(store.calls, [])

    def test_skips_empty_and_unclosed_fences_but_keeps_valid_blocks(self) -> None:
        store = _RecordingStore()
        markdown = (
            "# 可导入\n"
            "```js\nconsole.log('ok');\n```\n"
            "```python\n \t\n```\n"
            "~~~rust\nfn main() {}\n"
        )

        result = import_markdown_snippets(markdown, store)  # type: ignore[arg-type]

        self.assertEqual(result["imported_count"], 1)
        self.assertEqual(store.calls[0]["content"], "console.log('ok');\n")
        self.assertEqual(store.calls[0]["language"], "js")
        self.assertEqual(result["unrecognized_count"], 2)
        messages = result["unrecognized"]
        self.assertTrue(any("为空" in message for message in messages))  # type: ignore[union-attr]
        self.assertTrue(any("未闭合" in message for message in messages))  # type: ignore[union-attr]

    def test_continues_importing_after_a_save_failure(self) -> None:
        class _FailingStore(_RecordingStore):
            def create_clip(self, **values: object) -> dict[str, object]:
                if values["content"] == "first()\n":
                    self.calls.append(values)
                    raise RuntimeError("storage unavailable")
                return super().create_clip(**values)

        store = _FailingStore()
        markdown = "```python\nfirst()\n```\n```python\nsecond()\n```\n"

        result = import_markdown_snippets(markdown, store)  # type: ignore[arg-type]

        self.assertEqual(result["imported_count"], 1)
        self.assertEqual(store.calls[1]["content"], "second()\n")
        self.assertEqual(result["unrecognized_count"], 1)
        self.assertIn("第 1 行", result["unrecognized"][0])  # type: ignore[index]


if __name__ == "__main__":
    unittest.main()
