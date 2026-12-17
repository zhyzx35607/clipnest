"""Tag intersections and code-snippet Markdown exports through real entry points."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from typing import Any, Iterator

from fastapi.testclient import TestClient

from clipnest.app import create_app


ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def _client() -> Iterator[tuple[TestClient, Path]]:
    with tempfile.TemporaryDirectory(prefix="clipnest-tagged-bundle-") as directory:
        database_path = Path(directory) / "clipnest.sqlite3"
        app = create_app(database_path)
        try:
            with TestClient(app) as client:
                yield client, database_path
        finally:
            template_store = getattr(app.state, "snippet_template_store", None)
            if template_store is not None:
                template_store.close()
            store = getattr(app.state, "collection_store", None)
            if store is not None:
                store.close()


def _create_clip(
    client: TestClient,
    *,
    title: str,
    source_type: str,
    tags: list[str],
    content: str,
    language: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "title": title,
        "source_type": source_type,
        "tags": tags,
        "content": content,
    }
    if language is not None:
        payload["language"] = language
    response = client.post("/api/clips", json=payload)
    if response.status_code != 201:
        raise AssertionError(response.text)
    return response.json()


def _run_cli(*arguments: str) -> subprocess.CompletedProcess[str]:
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        [str(ROOT / "src"), environment.get("PYTHONPATH", "")]
    ).rstrip(os.pathsep)
    return subprocess.run(
        [sys.executable, "-m", "clipnest", *arguments],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )


class TaggedSnippetBundleExportTests(unittest.TestCase):
    def test_zip_download_exports_tagged_snippets_as_individual_exact_files(self) -> None:
        snippets = {
            "Deploy helper": {
                "tags": ["bundle", "python"],
                "language": "python",
                "content": 'def deploy():\n    return "SHIP_IT"\n',
            },
            "Greeting helper": {
                "tags": ["bundle", "shell"],
                "language": "shell",
                "content": "printf 'hello'\n\n",
            },
        }
        with _client() as (client, _database_path):
            created = {}
            for title, snippet in snippets.items():
                created[title] = _create_clip(
                    client,
                    title=title,
                    source_type="code",
                    tags=snippet["tags"],
                    language=snippet["language"],
                    content=snippet["content"],
                )

            preview_response = client.post(
                "/api/bundle-export/preview",
                json={"tags": ["bundle"], "format": "zip"},
            )
            self.assertEqual(preview_response.status_code, 200, preview_response.text)
            preview = preview_response.json()
            self.assertEqual(preview["count"], 2)
            previews_by_title = {item["title"]: item for item in preview["items"]}
            self.assertEqual(set(previews_by_title), set(snippets))

            download_response = client.post(
                "/api/bundle-export/download",
                json={"tags": ["bundle"], "format": "zip"},
            )
            self.assertEqual(download_response.status_code, 200, download_response.text)
            self.assertEqual(download_response.headers["content-type"], "application/zip")

            with zipfile.ZipFile(BytesIO(download_response.content)) as archive:
                self.assertIsNone(archive.testzip())
                names = archive.namelist()
                self.assertIn("索引.md", names)
                self.assertIn("索引.json", names)
                self.assertEqual(len(names), len(snippets) + 2)

                markdown_index = archive.read("索引.md").decode("utf-8")
                records = json.loads(archive.read("索引.json").decode("utf-8"))[
                    "收藏内容"
                ]
                records_by_title = {record["标题"]: record for record in records}
                self.assertEqual(set(records_by_title), set(snippets))

                for title, snippet in snippets.items():
                    with self.subTest(title=title):
                        filename = previews_by_title[title]["archive_filename"]
                        self.assertTrue(filename.startswith("代码/"))
                        expected_extension = (
                            ".py" if snippet["language"] == "python" else ".sh"
                        )
                        self.assertTrue(filename.endswith(expected_extension))
                        self.assertEqual(
                            archive.read(filename).decode("utf-8"), snippet["content"]
                        )
                        record = records_by_title[title]
                        self.assertEqual(record["标签"], snippet["tags"])
                        self.assertEqual(record["代码文件"], filename)
                        self.assertEqual(record["正文"], snippet["content"])
                        self.assertIn(title, markdown_index)
                        self.assertIn(
                            "- 标签：" + "、".join(snippet["tags"]), markdown_index
                        )
                        self.assertIn(f"- 代码文件：`{filename}`", markdown_index)

    def test_api_and_cli_use_and_tag_matching_and_export_code_metadata(self) -> None:
        with _client() as (client, database_path):
            target = _create_clip(
                client,
                title="Deploy helper",
                source_type="code",
                tags=["bundle", "python"],
                language="python",
                content='def deploy():\n    return "TAG_BUNDLE_INCLUDED"\n',
            )
            only_bundle = _create_clip(
                client,
                title="Bundle-only helper",
                source_type="code",
                tags=["bundle"],
                language="python",
                content='print("TAG_BUNDLE_ONLY")\n',
            )
            only_python = _create_clip(
                client,
                title="Python-only helper",
                source_type="code",
                tags=["python"],
                language="python",
                content='print("TAG_PYTHON_ONLY")\n',
            )
            near_match = _create_clip(
                client,
                title="Near-match helper",
                source_type="code",
                tags=["bundle-extra", "python"],
                language="python",
                content='print("TAG_NEAR_MATCH")\n',
            )
            non_code = _create_clip(
                client,
                title="Text with both tags",
                source_type="text",
                tags=["bundle", "python"],
                content="TAG_NON_CODE",
            )

            repeated_tags = client.get(
                "/api/clips",
                params=[("tags", "bundle"), ("tags", "python")],
            )
            self.assertEqual(repeated_tags.status_code, 200, repeated_tags.text)
            repeated_results = repeated_tags.json()
            self.assertEqual(
                {clip["id"] for clip in repeated_results},
                {target["id"], non_code["id"]},
            )
            self.assertNotIn(only_bundle["id"], {clip["id"] for clip in repeated_results})
            self.assertNotIn(only_python["id"], {clip["id"] for clip in repeated_results})
            self.assertNotIn(near_match["id"], {clip["id"] for clip in repeated_results})

            comma_tags = client.get(
                "/api/clips", params={"tags": "bundle,python"}
            )
            self.assertEqual(comma_tags.status_code, 200, comma_tags.text)
            self.assertEqual(
                {clip["id"] for clip in comma_tags.json()},
                {target["id"], non_code["id"]},
            )

            preview = client.post(
                "/api/bundle-export/preview",
                json={"tags": ["bundle", "python"], "format": "markdown"},
            )
            self.assertEqual(preview.status_code, 200, preview.text)
            preview_body = preview.json()
            self.assertEqual(preview_body["count"], 1)
            self.assertEqual(preview_body["items"][0]["id"], target["id"])
            self.assertEqual(preview_body["items"][0]["kind"], "代码片段")

            download = client.post(
                "/api/bundle-export/download",
                json={"tags": ["bundle", "python"], "format": "markdown"},
            )
            self.assertEqual(download.status_code, 200, download.text)
            self.assertEqual(
                download.headers["content-type"], "text/markdown; charset=utf-8"
            )
            markdown = download.content.decode("utf-8")
            self.assertIn("## 1. Deploy helper", markdown)
            self.assertIn("- 类型：代码片段", markdown)
            self.assertIn("- 标签：bundle、python", markdown)
            self.assertIn("- 语言：python", markdown)
            self.assertIn(
                '```python\ndef deploy():\n    return "TAG_BUNDLE_INCLUDED"\n```',
                markdown,
            )
            for excluded in (
                "Bundle-only helper",
                "Python-only helper",
                "Near-match helper",
                "TAG_NON_CODE",
                "TAG_BUNDLE_ONLY",
                "TAG_PYTHON_ONLY",
                "TAG_NEAR_MATCH",
            ):
                self.assertNotIn(excluded, markdown)

            output_path = database_path.with_name("cli-export.md")
            cli_result = _run_cli(
                "export-snippets",
                "bundle",
                "python",
                "--output",
                str(output_path),
                "--db-path",
                str(database_path),
            )
            self.assertEqual(cli_result.returncode, 0, cli_result.stderr)
            self.assertIn("已将 1 条", cli_result.stdout)
            cli_markdown = output_path.read_text(encoding="utf-8")
            self.assertIn("## 1. Deploy helper", cli_markdown)
            self.assertIn("- 类型：代码片段", cli_markdown)
            self.assertIn("- 标签：bundle、python", cli_markdown)
            self.assertIn("- 语言：python", cli_markdown)
            self.assertIn('```python\ndef deploy():\n    return "TAG_BUNDLE_INCLUDED"\n```', cli_markdown)
            self.assertNotIn("TAG_BUNDLE_ONLY", cli_markdown)
            self.assertNotIn("TAG_NON_CODE", cli_markdown)

    def test_no_match_is_empty_in_api_and_writes_explanatory_cli_markdown(self) -> None:
        with _client() as (client, database_path):
            _create_clip(
                client,
                title="Existing tagged helper",
                source_type="code",
                tags=["bundle", "python"],
                language="python",
                content='print("TAG_EXISTING")\n',
            )

            no_match = client.get(
                "/api/clips",
                params=[("tags", "bundle"), ("tags", "missing")],
            )
            self.assertEqual(no_match.status_code, 200, no_match.text)
            self.assertEqual(no_match.json(), [])

            preview = client.post(
                "/api/bundle-export/preview",
                json={"tags": ["bundle", "missing"], "format": "markdown"},
            )
            self.assertEqual(preview.status_code, 200, preview.text)
            self.assertEqual(preview.json()["count"], 0)

            download = client.post(
                "/api/bundle-export/download",
                json={"tags": ["bundle", "missing"], "format": "markdown"},
            )
            self.assertEqual(download.status_code, 422, download.text)

            output_path = database_path.with_name("empty-export.md")
            cli_result = _run_cli(
                "export-snippets",
                "bundle",
                "missing",
                "--output",
                str(output_path),
                "--db-path",
                str(database_path),
            )
            self.assertEqual(cli_result.returncode, 0, cli_result.stderr)
            self.assertIn("未找到", cli_result.stdout)
            empty_markdown = output_path.read_text(encoding="utf-8")
            self.assertIn("bundle", empty_markdown)
            self.assertIn("missing", empty_markdown)
            self.assertIn("没有找到", empty_markdown)
            self.assertNotIn("TAG_EXISTING", empty_markdown)

    def test_legacy_code_snippet_type_is_included_in_tagged_bundle_export(self) -> None:
        with _client() as (client, database_path):
            snippet = _create_clip(
                client,
                title="Legacy helper",
                source_type="code",
                tags=["legacy"],
                language="python",
                content='print("TAG_LEGACY_CODE")\n',
            )
            store = client.app.state.collection_store
            with store._connection:
                store._connection.execute(
                    "UPDATE clips SET source_type = 'code_snippet' WHERE id = ?",
                    (snippet["id"],),
                )

            preview = client.post(
                "/api/bundle-export/preview",
                json={"tags": ["legacy"], "format": "markdown"},
            )
            self.assertEqual(preview.status_code, 200, preview.text)
            self.assertEqual(preview.json()["count"], 1)
            self.assertEqual(preview.json()["items"][0]["kind"], "代码片段")

            download = client.post(
                "/api/bundle-export/download",
                json={"tags": ["legacy"], "format": "markdown"},
            )
            self.assertEqual(download.status_code, 200, download.text)
            markdown = download.content.decode("utf-8")
            self.assertIn("- 类型：代码片段", markdown)
            self.assertIn("- 语言：python", markdown)
            self.assertIn('```python\nprint("TAG_LEGACY_CODE")\n```', markdown)

            output_path = database_path.with_name("legacy-export.md")
            cli_result = _run_cli(
                "export-snippets",
                "legacy",
                "--output",
                str(output_path),
                "--db-path",
                str(database_path),
            )
            self.assertEqual(cli_result.returncode, 0, cli_result.stderr)
            self.assertIn("已将 1 条", cli_result.stdout)
            cli_markdown = output_path.read_text(encoding="utf-8")
            self.assertIn("Legacy helper", cli_markdown)
            self.assertIn("TAG_LEGACY_CODE", cli_markdown)


if __name__ == "__main__":
    unittest.main()
