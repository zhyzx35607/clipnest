"""Render selected ClipNest items as Markdown, JSON, or a ZIP archive."""

from __future__ import annotations

import json
import mimetypes
import re
import zipfile
from dataclasses import dataclass
from io import BytesIO
from pathlib import PurePosixPath
from typing import Sequence
from urllib.parse import quote, urlsplit

from clipnest.collections import CollectionStore
from clipnest.offline_snapshots import SnapshotStore
from clipnest.snippet_templates import SnippetTemplateStore


@dataclass(frozen=True)
class ExportFile:
    content: bytes
    filename: str
    media_type: str


class BundleExportService:
    """Build compact export previews and downloadable files from SQLite data."""

    def __init__(
        self,
        store: CollectionStore,
        template_store: SnippetTemplateStore | None = None,
    ) -> None:
        self.store = store
        self.template_store = template_store
        self._snapshot_store: SnapshotStore | None = None

    def preview(
        self,
        clip_ids: Sequence[int | str],
        export_format: str = "markdown",
        template_ids: Sequence[int | str] = (),
    ) -> dict[str, object]:
        normalized_format = self._normalize_format(export_format)
        items = self._selected_items(
            clip_ids,
            template_ids,
            restore_snapshot_content=normalized_format == "markdown",
        )
        filenames = self._archive_filenames(
            items, include_code=normalized_format == "zip"
        )
        suffix = {"markdown": ".md", "json": ".json", "zip": ".zip"}[
            normalized_format
        ]
        preview_items = []
        for item in items:
            preview_item = {
                "id": item["id"],
                "kind": item["kind"],
                "title": item["title"],
                "tags": item["tags"],
                "created_at": item["created_at"],
                "source": item["source"],
                "archive_filename": filenames.get(item["key"]),
            }
            if normalized_format == "markdown":
                corrected_text = str(item["corrected_ocr_text"])
                raw_text = str(item["raw_ocr_text"])
                preview_item.update(
                    {
                        "url": item["url"],
                        "content": item["content"],
                        "notes": item["notes"],
                        "image_text": corrected_text or raw_text,
                        "image_text_label": (
                            "图片文字（已修订）"
                            if corrected_text
                            else "图片文字（原始识别结果）"
                        ),
                    }
                )
            preview_items.append(preview_item)
        return {
            "count": len(items),
            "filename": f"收藏导出{suffix}",
            "format": normalized_format,
            "items": preview_items,
        }

    def export(
        self,
        clip_ids: Sequence[int | str],
        export_format: str,
        template_ids: Sequence[int | str] = (),
    ) -> ExportFile:
        normalized_format = self._normalize_format(export_format)
        items = self._selected_items(
            clip_ids,
            template_ids,
            restore_snapshot_content=normalized_format == "markdown",
        )
        if not items:
            raise ValueError("请至少选择一条收藏内容")

        if normalized_format == "markdown":
            return ExportFile(
                self._markdown(items, self._archive_filenames(items)).encode("utf-8"),
                "收藏导出.md",
                "text/markdown; charset=utf-8",
            )
        if normalized_format == "json":
            return ExportFile(
                self._json(items, self._archive_filenames(items)).encode("utf-8"),
                "收藏导出.json",
                "application/json; charset=utf-8",
            )
        return ExportFile(
            self._zip(items), "收藏导出.zip", "application/zip"
        )

    def _selected_items(
        self,
        clip_ids: Sequence[int | str],
        template_ids: Sequence[int | str],
        *,
        restore_snapshot_content: bool,
    ) -> list[dict[str, object]]:
        clips = [self.store.get_clip(clip_id) for clip_id in self._unique_ids(clip_ids)]
        templates = []
        if template_ids:
            if self.template_store is None:
                raise ValueError("当前未启用模板导出")
            templates = [
                self.template_store.get_template(template_id)
                for template_id in self._unique_ids(template_ids)
            ]

        items = [
            self._clip_item(clip, restore_snapshot_content=restore_snapshot_content)
            for clip in clips
        ]
        items.extend(self._template_item(template) for template in templates)
        return items

    def _clip_item(
        self, clip: dict[str, object], *, restore_snapshot_content: bool
    ) -> dict[str, object]:
        source_type = str(clip["source_type"])
        normalized_source_type = re.sub(r"[\s-]+", "_", source_type.lower())
        if normalized_source_type == "code_snippet":
            source_type = "code"
        kind = {
            "code": "代码片段",
            "image": "图片",
            "text": "文字",
            "web": "网页",
            "link": "链接",
        }.get(source_type, "收藏")
        image = self.store.get_clip_image(clip["id"]) if source_type == "image" else None
        content = str(clip["content"])
        if restore_snapshot_content and not content:
            if self._snapshot_store is None:
                self._snapshot_store = SnapshotStore(
                    self.store.database_path, initialize=False
                )
            snapshot = self._snapshot_store.load_snapshot(int(clip["id"]))
            if snapshot is not None:
                content = str(snapshot["content"])
        return {
            "key": f"clip-{clip['id']}",
            "id": clip["id"],
            "bundle_id": clip["bundle_id"],
            "kind": kind,
            "source_type": source_type,
            "title": str(clip["title"]),
            "tags": list(clip["tags"]),
            "favorited": bool(clip["favorited"]),
            "language": str(clip["language"] or ""),
            "created_at": str(clip["created_at"]),
            "source": str(clip["url"] or clip["source_domain"] or "未记录来源"),
            "url": str(clip["url"]),
            "content": content,
            "notes": str(clip["notes"]),
            "raw_ocr_text": str(clip["raw_ocr_text"]),
            "corrected_ocr_text": str(clip["corrected_ocr_text"]),
            "image": image,
        }

    def _template_item(self, template: dict[str, object]) -> dict[str, object]:
        source = "未记录来源"
        source_clip_id = template["source_clip_id"]
        if source_clip_id is not None:
            try:
                source_clip = self.store.get_clip(source_clip_id)
            except LookupError:
                source = f"来源剪藏 #{source_clip_id}"
            else:
                source = str(source_clip["url"] or source_clip["title"])
        return {
            "key": f"template-{template['id']}",
            "id": template["id"],
            "kind": "模板",
            "source_type": "template",
            "title": str(template["name"]),
            "tags": [],
            "favorited": False,
            "language": "",
            "created_at": str(template["created_at"]),
            "source": source,
            "url": "",
            "content": str(template["body"]),
            "notes": "",
            "raw_ocr_text": "",
            "corrected_ocr_text": "",
            "image": None,
        }

    def _zip(self, items: list[dict[str, object]]) -> bytes:
        filenames = self._archive_filenames(items, include_code=True)
        output = BytesIO()
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("索引.md", self._markdown(items, filenames))
            archive.writestr("索引.json", self._json(items, filenames))
            for item in items:
                image = item["image"]
                filename = filenames.get(item["key"])
                if image is not None and filename:
                    archive.writestr(filename, image["image_data"])
                elif item["source_type"] == "code" and filename:
                    archive.writestr(filename, str(item["content"]).encode("utf-8"))
        return output.getvalue()

    @staticmethod
    def _json(items: list[dict[str, object]], filenames: dict[str, str]) -> str:
        records = []
        for item in items:
            image = item["image"]
            records.append(
                {
                    "id": item["id"],
                    "类型": item["kind"],
                    "标题": item["title"],
                    "标签": item["tags"],
                    "创建时间": item["created_at"],
                    "来源": item["source"],
                    "bundle_id": item.get("bundle_id"),
                    "链接": item["url"],
                    "正文": item["content"],
                    "备注": item["notes"],
                    "favorited": item["favorited"],
                    "图片文字": item["corrected_ocr_text"] or item["raw_ocr_text"],
                    "原图文件": (
                        filenames.get(item["key"]) if image is not None else None
                    ),
                    "图片类型": image["mime_type"] if image is not None else None,
                    "语言": item["language"] if item["source_type"] == "code" else None,
                    "代码文件": (
                        filenames.get(item["key"])
                        if item["source_type"] == "code"
                        else None
                    ),
                }
            )
        return json.dumps({"收藏内容": records}, ensure_ascii=False, indent=2) + "\n"

    @staticmethod
    def _markdown(items: list[dict[str, object]], filenames: dict[str, str]) -> str:
        sections = ["# 收藏内容导出", "", f"共 {len(items)} 条内容", ""]
        for number, item in enumerate(items, 1):
            title = BundleExportService._markdown_text(str(item["title"]).strip()) or "未命名收藏"
            url = str(item["url"])
            source = str(item["source"])
            source_text = (
                BundleExportService._markdown_link(url)
                if url
                else BundleExportService._markdown_text(source)
            )
            sections.extend(
                [
                    f"## {number}. {title}",
                    "",
                    f"- 类型：{BundleExportService._markdown_text(str(item['kind']))}",
                    "- 标签："
                    + (
                        "、".join(
                            BundleExportService._markdown_text(str(tag))
                            for tag in item["tags"]
                        )
                        if item["tags"]
                        else "无"
                    ),
                    f"- 创建时间：{BundleExportService._markdown_text(str(item['created_at']))}",
                    f"- 来源：{source_text}",
                ]
            )
            if item["source_type"] == "code":
                language = str(item["language"]).strip()
                sections.extend(
                    [
                        f"- 语言：{BundleExportService._markdown_text(language) or '未指定'}",
                    ]
                )
                code_filename = filenames.get(item["key"])
                if code_filename:
                    sections.append(f"- 代码文件：`{code_filename}`")
                sections.extend(
                    [
                        "",
                        "### 代码内容",
                        "",
                        BundleExportService._markdown_code(
                            str(item["content"]), language
                        ),
                    ]
                )
            image_filename = (
                filenames.get(item["key"]) if item["image"] is not None else None
            )
            if image_filename:
                sections.extend(["", f"原图文件：`{image_filename}`（完整原图请下载 ZIP 包）"])
            if item["source_type"] != "code":
                if item["content"]:
                    sections.extend(["", "### 已保存正文", "", str(item["content"])])
                else:
                    if item["notes"]:
                        body_notice = (
                            "未保存网页正文；仅保存了备注。"
                            if item["kind"] in {"网页", "链接"}
                            else "未保存正文；仅保存了备注。"
                        )
                    elif item["kind"] == "链接":
                        body_notice = "仅保存了链接，未保存网页正文。"
                    elif item["kind"] == "网页":
                        body_notice = "未保存网页正文。"
                    else:
                        body_notice = "未保存正文。"
                    sections.extend(["", "### 已保存内容", "", body_notice])
            if item["notes"]:
                sections.extend(["", "### 备注", "", str(item["notes"])])
            corrected_text = str(item["corrected_ocr_text"])
            raw_text = str(item["raw_ocr_text"])
            image_text = corrected_text or raw_text
            if image_text:
                image_text_label = (
                    "图片文字（已修订）"
                    if corrected_text
                    else "图片文字（原始识别结果）"
                )
                sections.extend(["", f"### {image_text_label}", "", image_text])
            sections.append("")
        return "\n".join(sections).rstrip() + "\n"

    @staticmethod
    def _markdown_text(value: str) -> str:
        normalized = value.replace("\r", " ").replace("\n", " ")
        return re.sub(r"([\\`*_{}\[\]()#+\-.!|<>])", r"\\\1", normalized)

    @staticmethod
    def _markdown_code(content: str, language: str) -> str:
        fence_character = "~" if "`" in language else "`"
        longest_fence = max(
            (
                len(match.group(0))
                for match in re.finditer(
                    re.escape(fence_character) + "+", content
                )
            ),
            default=0,
        )
        fence = fence_character * max(3, longest_fence + 1)
        info_string = re.sub(r"[\r\n]", " ", language).strip()
        trailing_newline = "" if content.endswith("\n") else "\n"
        return f"{fence}{info_string}\n{content}{trailing_newline}{fence}"

    @staticmethod
    def _markdown_link(url: str) -> str:
        label = BundleExportService._markdown_text(url)
        try:
            parsed = urlsplit(url)
        except ValueError:
            return label
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
            return label
        destination = quote(url, safe=":/?#[]@!$&'()*+,;=%")
        return f"[{label}](<{destination}>)"

    @staticmethod
    def _archive_filenames(
        items: list[dict[str, object]], include_code: bool = False
    ) -> dict[str, str]:
        filenames = {}
        for item in items:
            image = item["image"]
            if image is not None:
                original_name = PurePosixPath(str(image["filename"]).replace("\\", "/")).name
                extension = PurePosixPath(original_name).suffix
                if (
                    not extension
                    or len(extension) > 12
                    or not re.fullmatch(r"\.[\w-]+", extension)
                ):
                    extension = mimetypes.guess_extension(str(image["mime_type"])) or ".img"
                original_extension = PurePosixPath(original_name).suffix
                base = (
                    original_name[: -len(original_extension)]
                    if original_extension
                    else original_name
                )
                safe_base = BundleExportService._safe_filename(base) or f"图片-{item['id']}"
                filenames[item["key"]] = f"图片/{item['id']}-{safe_base}{extension}"
            elif include_code and item["source_type"] == "code":
                safe_title = BundleExportService._safe_filename(str(item["title"]))
                safe_title = safe_title or f"代码片段-{item['id']}"
                extension = BundleExportService._snippet_extension(
                    str(item["language"])
                )
                filenames[item["key"]] = f"代码/{safe_title}-{item['id']}{extension}"
        return filenames

    @staticmethod
    def _snippet_extension(language: str) -> str:
        extensions = {
            "bash": ".sh",
            "c": ".c",
            "c#": ".cs",
            "c++": ".cpp",
            "clojure": ".clj",
            "css": ".css",
            "dart": ".dart",
            "dockerfile": ".dockerfile",
            "go": ".go",
            "golang": ".go",
            "html": ".html",
            "java": ".java",
            "javascript": ".js",
            "js": ".js",
            "jsx": ".jsx",
            "json": ".json",
            "kotlin": ".kt",
            "kotlin-script": ".kts",
            "lua": ".lua",
            "markdown": ".md",
            "objective-c": ".m",
            "objective-c++": ".mm",
            "perl": ".pl",
            "php": ".php",
            "powershell": ".ps1",
            "python": ".py",
            "python3": ".py",
            "r": ".r",
            "ruby": ".rb",
            "rust": ".rs",
            "scala": ".scala",
            "scss": ".scss",
            "shell": ".sh",
            "sql": ".sql",
            "swift": ".swift",
            "typescript": ".ts",
            "ts": ".ts",
            "tsx": ".tsx",
            "text": ".txt",
            "plaintext": ".txt",
            "vue": ".vue",
            "xml": ".xml",
            "yaml": ".yaml",
            "yml": ".yml",
        }
        normalized_language = language.strip().lower()
        return extensions.get(normalized_language, ".txt")

    @staticmethod
    def _safe_filename(value: str) -> str:
        return re.sub(r"[\x00-\x1f\x7f/\\:*?\"<>|]", "_", value).strip(" .")[:100]

    @staticmethod
    def _normalize_format(export_format: str) -> str:
        aliases = {
            "md": "markdown",
            "markdown": "markdown",
            "json": "json",
            "zip": "zip",
        }
        try:
            return aliases[export_format.lower()]
        except (AttributeError, KeyError) as exc:
            raise ValueError("导出格式必须是 Markdown、JSON 或 ZIP") from exc

    @staticmethod
    def _unique_ids(values: Sequence[int | str]) -> list[int | str]:
        if isinstance(values, (str, bytes)):
            raise ValueError("编号列表格式无效")
        result = []
        seen = set()
        for value in values:
            if isinstance(value, bool):
                raise ValueError("编号必须是正整数")
            try:
                normalized = int(value)
            except (TypeError, ValueError) as exc:
                raise ValueError("编号必须是正整数") from exc
            if normalized < 1:
                raise ValueError("编号必须是正整数")
            if normalized not in seen:
                result.append(normalized)
                seen.add(normalized)
        return result
