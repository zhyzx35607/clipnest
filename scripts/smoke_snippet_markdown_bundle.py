#!/usr/bin/env python3
"""Exercise code-snippet tag filtering and Markdown bundle export via ClipNest."""

from __future__ import annotations

import re
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

TAG = "snippetmarkdownsmoke"
MISSING_TAG = "snippetmarkdownsmoke-no-match"
TARGET_TITLE = "Snippet Markdown bundle smoke target"
TARGET_CONTENT = 'def snippet_markdown_smoke():\n    return "SNIPPET_MARKDOWN_CODE_INCLUDED"\n'
EXCLUDED_TITLE = "Snippet Markdown bundle excluded near-match"
EXCLUDED_CONTENT = 'print("SNIPPET_MARKDOWN_CODE_EXCLUDED")\n'


def create_code_clip(
    client: TestClient, *, title: str, content: str, tag: str
) -> dict[str, Any]:
    response = client.post(
        "/api/clips",
        json={
            "title": title,
            "source_type": "code",
            "content": content,
            "language": "python",
            "tags": [tag],
        },
    )
    assert response.status_code == 201, response.text
    created = response.json()
    assert created["source_type"] == "code", created
    assert created["content"] == content, created
    assert created["language"] == "python", created
    assert created["tags"] == [tag], created
    return created


def assert_python_fence(markdown: str, content: str) -> None:
    match = re.search(r"(?ms)^```([^\n`]*)\n(.*?)\n```", markdown)
    assert match is not None, "Markdown export must include a fenced code block"
    assert match.group(1) == "python", match.group(0)
    assert match.group(2) == content.rstrip("\n"), match.group(0)


def run_smoke() -> None:
    from clipnest.app import create_app

    with tempfile.TemporaryDirectory(prefix="clipnest-snippet-markdown-") as directory:
        app = create_app(Path(directory) / "clipnest.sqlite3")
        try:
            with TestClient(app) as client:
                target = create_code_clip(
                    client, title=TARGET_TITLE, content=TARGET_CONTENT, tag=TAG
                )
                excluded = create_code_clip(
                    client,
                    title=EXCLUDED_TITLE,
                    content=EXCLUDED_CONTENT,
                    tag=f"{TAG}-extra",
                )
                other = create_code_clip(
                    client,
                    title="Snippet Markdown bundle unrelated tag",
                    content='print("SNIPPET_MARKDOWN_OTHER_TAG")\n',
                    tag="snippetmarkdownother",
                )
                non_code_response = client.post(
                    "/api/clips",
                    json={
                        "title": "Snippet Markdown bundle non-code match",
                        "source_type": "text",
                        "content": "SNIPPET_MARKDOWN_NON_CODE_INCLUDED",
                        "tags": [TAG],
                    },
                )
                assert non_code_response.status_code == 201, non_code_response.text
                non_code = non_code_response.json()

                filtered_response = client.get("/api/clips", params={"tag": TAG})
                assert filtered_response.status_code == 200, filtered_response.text
                filtered = filtered_response.json()
                assert {clip["id"] for clip in filtered} == {
                    target["id"],
                    non_code["id"],
                }, filtered
                assert excluded["id"] not in {clip["id"] for clip in filtered}
                assert other["id"] not in {clip["id"] for clip in filtered}

                database_path = Path(directory) / "clipnest.sqlite3"
                markdown_path = Path(directory) / "matching-snippets.md"
                environment = os.environ.copy()
                environment["PYTHONPATH"] = os.pathsep.join(
                    [str(ROOT / "src"), environment.get("PYTHONPATH", "")]
                ).rstrip(os.pathsep)
                command = [
                    sys.executable,
                    "-m",
                    "clipnest",
                    "export-snippets",
                    TAG,
                    "--output",
                    str(markdown_path),
                    "--db-path",
                    str(database_path),
                ]
                cli_result = subprocess.run(
                    command,
                    cwd=ROOT,
                    env=environment,
                    check=True,
                    capture_output=True,
                    text=True,
                )
                assert "已将 1 条" in cli_result.stdout, cli_result.stdout
                markdown = markdown_path.read_text(encoding="utf-8")
                assert TARGET_TITLE in markdown, markdown
                assert f"- 标签：{TAG}" in markdown, markdown
                assert_python_fence(markdown, TARGET_CONTENT)
                assert EXCLUDED_TITLE not in markdown, markdown
                assert EXCLUDED_CONTENT.strip() not in markdown, markdown
                assert "SNIPPET_MARKDOWN_OTHER_TAG" not in markdown, markdown
                assert "SNIPPET_MARKDOWN_NON_CODE_INCLUDED" not in markdown, markdown

                download_response = client.post(
                    "/api/bundle-export/download",
                    json={
                        "clip_ids": [
                            clip["id"]
                            for clip in filtered
                            if clip["source_type"] == "code"
                        ],
                        "format": "markdown",
                    },
                )
                assert download_response.status_code == 200, download_response.text
                assert download_response.headers["content-type"] == (
                    "text/markdown; charset=utf-8"
                ), download_response.headers
                markdown = download_response.content.decode("utf-8")
                assert TARGET_TITLE in markdown, markdown
                assert f"- 标签：{TAG}" in markdown, markdown
                assert_python_fence(markdown, TARGET_CONTENT)
                assert EXCLUDED_TITLE not in markdown, markdown
                assert EXCLUDED_CONTENT.strip() not in markdown, markdown
                assert "SNIPPET_MARKDOWN_OTHER_TAG" not in markdown, markdown

                empty_response = client.get(
                    "/api/clips", params={"tag": MISSING_TAG}
                )
                assert empty_response.status_code == 200, empty_response.text
                assert empty_response.json() == [], empty_response.json()
                empty_path = Path(directory) / "empty-snippets.md"
                empty_cli_result = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "clipnest",
                        "export-snippets",
                        MISSING_TAG,
                        "--output",
                        str(empty_path),
                        "--db-path",
                        str(database_path),
                    ],
                    cwd=ROOT,
                    env=environment,
                    check=True,
                    capture_output=True,
                    text=True,
                )
                assert "未找到" in empty_cli_result.stdout, empty_cli_result.stdout
                empty_markdown = empty_path.read_text(encoding="utf-8")
                assert MISSING_TAG in empty_markdown, empty_markdown
                assert "没有找到带有此标签的代码片段" in empty_markdown, empty_markdown
        finally:
            template_store = getattr(app.state, "snippet_template_store", None)
            if template_store is not None:
                template_store.close()
            store = getattr(app.state, "collection_store", None)
            if store is not None:
                store.close()


def main() -> None:
    run_smoke()
    print("PASS: snippet tag filtering and Markdown bundle export")


if __name__ == "__main__":
    main()
