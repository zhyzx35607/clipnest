"""Import code snippets from Markdown fenced code blocks."""

from __future__ import annotations

import re
from dataclasses import dataclass

from clipnest.collections import CollectionStore


@dataclass(frozen=True)
class _CodeBlock:
    title: str
    content: str
    language: str | None
    start_line: int


_FENCE_OPEN_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_ATX_HEADING_RE = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+|$)(.*?)[ \t]*$")
_CLOSING_HASHES_RE = re.compile(r"[ \t]+#+[ \t]*$")


def import_markdown_snippets(markdown: str, store: CollectionStore) -> dict[str, object]:
    """Create code clips for valid fenced blocks, reporting skipped blocks."""
    if not isinstance(markdown, str):
        return _result([], ["Markdown 内容必须是字符串。"])
    if not markdown.strip():
        return _result([], ["Markdown 内容为空，请提供包含代码围栏的内容。"])

    blocks, unrecognized = _parse_code_blocks(markdown)
    imported: list[dict[str, object]] = []
    for block in blocks:
        try:
            imported.append(
                store.create_clip(
                    source_type="code",
                    title=block.title,
                    content=block.content,
                    language=block.language,
                )
            )
        except Exception:
            unrecognized.append(f"第 {block.start_line} 行代码片段保存失败，已跳过。")
    if not blocks and not unrecognized:
        unrecognized.append("未找到代码围栏，未导入代码片段。")
    return _result(imported, unrecognized)


def _parse_code_blocks(markdown: str) -> tuple[list[_CodeBlock], list[str]]:
    lines = markdown.splitlines(keepends=True)
    blocks: list[_CodeBlock] = []
    unrecognized: list[str] = []
    headings: list[tuple[int, str]] = []
    line_index = 0

    while line_index < len(lines):
        line = _without_line_ending(lines[line_index])
        opener = _FENCE_OPEN_RE.match(line)
        if opener is not None:
            fence = opener.group(1)
            info = opener.group(2)
            start_line = line_index + 1
            fence_character = fence[0]

            if fence_character == "`" and "`" in info:
                closing_index = _find_closing_fence(
                    lines, line_index + 1, fence_character, len(fence)
                )
                if closing_index is None:
                    unrecognized.append(
                        f"第 {start_line} 行的代码围栏格式无效或未闭合，已跳过。"
                    )
                    break
                unrecognized.append(f"第 {start_line} 行的代码围栏格式无效，已跳过。")
                line_index = closing_index + 1
                continue

            closing_index = _find_closing_fence(
                lines, line_index + 1, fence_character, len(fence)
            )

            if closing_index is None:
                unrecognized.append(f"第 {start_line} 行的代码围栏未闭合，已跳过该片段。")
                break

            body_lines = lines[line_index + 1 : closing_index]
            content = "".join(body_lines)
            if not content.strip():
                unrecognized.append(f"第 {start_line} 行代码围栏为空，已跳过。")
            else:
                title = headings[-1][1] if headings else f"代码片段 {len(blocks) + 1}"
                blocks.append(
                    _CodeBlock(title, content, _language_from_info(info), start_line)
                )
            line_index = closing_index + 1
            continue

        heading_match = _ATX_HEADING_RE.match(line)
        if heading_match is not None:
            level = len(heading_match.group(1))
            title = _CLOSING_HASHES_RE.sub("", heading_match.group(2)).strip()
            headings = [(heading_level, text) for heading_level, text in headings if heading_level < level]
            if title:
                headings.append((level, title))
        line_index += 1

    return blocks, unrecognized


def _is_closing_fence(line: str, character: str, minimum_length: int) -> bool:
    match = re.match(r"^ {0,3}(`+|~+)[ \t]*$", line)
    return (
        match is not None
        and match.group(1)[0] == character
        and len(match.group(1)) >= minimum_length
    )


def _find_closing_fence(
    lines: list[str], start_index: int, character: str, minimum_length: int
) -> int | None:
    for line_index in range(start_index, len(lines)):
        if _is_closing_fence(
            _without_line_ending(lines[line_index]), character, minimum_length
        ):
            return line_index
    return None


def _language_from_info(info: str) -> str | None:
    parts = info.strip().split(None, 1)
    if not parts:
        return None
    language = parts[0]
    if language.startswith("{.") and language.endswith("}"):
        language = language[2:-1]
    elif language.startswith("."):
        language = language[1:]
    return language or None


def _without_line_ending(line: str) -> str:
    if line.endswith("\r\n"):
        return line[:-2]
    if line.endswith(("\n", "\r")):
        return line[:-1]
    return line


def _result(imported: list[dict[str, object]], unrecognized: list[str]) -> dict[str, object]:
    return {
        "imported": imported,
        "imported_count": len(imported),
        "unrecognized": unrecognized,
        "unrecognized_count": len(unrecognized),
    }
