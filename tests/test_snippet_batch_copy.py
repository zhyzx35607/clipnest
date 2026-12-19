"""Browser coverage for merging selected code snippets into the clipboard."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from scripts.smoke_snippet_batch_copy import (
    FIRST_CONTENT,
    FIRST_LANGUAGE,
    FIRST_TITLE,
    MERGE_SEPARATOR,
    SECOND_CONTENT,
    SECOND_LANGUAGE,
    SECOND_TITLE,
    UNSELECTED_CONTENT,
    UNSELECTED_LANGUAGE,
    UNSELECTED_TITLE,
    assert_original_clips_unchanged,
    chromium_executable,
    create_clip,
    request_json,
    set_favorite,
    start_server,
    stop_server,
    use_short_temp_directory,
)


class SnippetBatchCopyTests(unittest.TestCase):
    def test_selected_snippets_reorder_copy_without_changing_saved_clips(self) -> None:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as error:
            self.skipTest(f"Python Playwright is unavailable: {error}")

        use_short_temp_directory()
        temporary_root = Path(
            os.environ.get("TMPDIR") or tempfile.gettempdir()
        ).expanduser().resolve()
        with tempfile.TemporaryDirectory(
            prefix="clipnest-snippet-batch-copy-test-", dir=temporary_root
        ) as directory:
            server, base_url = start_server(Path(directory) / "clipnest.sqlite3")
            try:
                first = create_clip(
                    base_url,
                    title=FIRST_TITLE,
                    content=FIRST_CONTENT,
                    language=FIRST_LANGUAGE,
                )
                second = create_clip(
                    base_url,
                    title=SECOND_TITLE,
                    content=SECOND_CONTENT,
                    language=SECOND_LANGUAGE,
                )
                unselected = create_clip(
                    base_url,
                    title=UNSELECTED_TITLE,
                    content=UNSELECTED_CONTENT,
                    language=UNSELECTED_LANGUAGE,
                )
                set_favorite(base_url, int(second["id"]), True)
                original_clips = [
                    request_json(base_url, f"/api/clips/{clip['id']}")
                    for clip in (first, second, unselected)
                ]
                self.assertEqual(
                    [clip["favorited"] for clip in original_clips],
                    [False, True, False],
                )
                assert_original_clips_unchanged(base_url, original_clips)

                with sync_playwright() as playwright:
                    try:
                        executable = chromium_executable(playwright.chromium)
                    except RuntimeError as error:
                        self.skipTest(str(error))
                    browser = playwright.chromium.launch(
                        headless=True,
                        executable_path=str(executable),
                        args=["--no-sandbox", "--disable-dev-shm-usage"],
                    )
                    try:
                        context = browser.new_context(
                            permissions=["clipboard-read", "clipboard-write"]
                        )
                        page = context.new_page()
                        page.goto(base_url, wait_until="domcontentloaded")
                        page.locator("#clipList").wait_for(state="visible")

                        page.locator(
                            f'#clipList input[data-clip-id="{first["id"]}"]'
                        ).check()
                        page.locator(
                            f'#clipList input[data-clip-id="{second["id"]}"]'
                        ).check()

                        preview = page.locator("#codeSnippetMergePreview")
                        initial_content = MERGE_SEPARATOR.join(
                            [FIRST_CONTENT, SECOND_CONTENT]
                        )
                        page.wait_for_function(
                            "expected => document.querySelector('#codeSnippetMergePreview')?.value === expected",
                            arg=initial_content,
                        )
                        self.assertEqual(preview.input_value(), initial_content)
                        order = page.locator("#codeSnippetMergeOrder > li")
                        self.assertEqual(order.count(), 2)
                        self.assertIn(FIRST_TITLE, order.nth(0).inner_text())
                        self.assertIn(SECOND_TITLE, order.nth(1).inner_text())

                        page.locator(
                            f'#codeSnippetMergeOrder button[data-action="move-code-snippet"]'
                            f'[data-id="{second["id"]}"][data-direction="up"]'
                        ).click()
                        expected_content = MERGE_SEPARATOR.join(
                            [SECOND_CONTENT, FIRST_CONTENT]
                        )
                        page.wait_for_function(
                            "expected => document.querySelector('#codeSnippetMergePreview')?.value === expected",
                            arg=expected_content,
                        )
                        self.assertEqual(preview.input_value(), expected_content)
                        self.assertNotIn(UNSELECTED_CONTENT, preview.input_value())
                        self.assertIn(SECOND_TITLE, order.nth(0).inner_text())
                        self.assertIn(FIRST_TITLE, order.nth(1).inner_text())

                        page.locator("#copyCodeSnippetMerge").click()
                        page.wait_for_function(
                            "expected => navigator.clipboard.readText().then(text => text === expected)",
                            arg=expected_content,
                            timeout=10_000,
                        )
                        self.assertEqual(
                            page.evaluate("navigator.clipboard.readText()"),
                            expected_content,
                        )
                        page.wait_for_function(
                            "() => /已复制/.test(document.querySelector('#codeSnippetMergeStatus')?.textContent || '')"
                        )
                        context.close()
                    finally:
                        browser.close()

                assert_original_clips_unchanged(base_url, original_clips)
            finally:
                stop_server(server)


if __name__ == "__main__":
    unittest.main()
