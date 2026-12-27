"""FastAPI application for managing saved links and collections."""

from __future__ import annotations

import os
import json
import csv
import uuid
import zipfile
from difflib import unified_diff
from io import BytesIO, StringIO
from threading import RLock
from pathlib import Path
from typing import Literal
from urllib.parse import quote, unquote

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StrictStr

from clipnest.browser_capture.routes import router as browser_capture_router
from clipnest.bookmark_export import (
    export_bookmark_folders,
    export_bookmark_folders_json,
    export_bookmarks_json,
)
from clipnest.bookmark_import import (
    parse_bookmark_entries,
    parse_bookmark_json_entries,
)
from clipnest.bundle_export import BundleExportService
from clipnest.collections import CollectionStore
from clipnest.epub_export.router import create_router as create_epub_router
from clipnest.image_text import ImageTextError, recognize_image
from clipnest.link_health.checker import check_url_accessibility
from clipnest.offline_snapshots import SnapshotStore
from clipnest.quick_capture import create_router
from clipnest.shared_collections.router import (
    create_router as create_shared_collections_router,
)
from clipnest.snippet_gallery import render_snippet_gallery
from clipnest.snippet_markdown_import import import_markdown_snippets
from clipnest.snippet_templates import (
    SnippetTemplateStore,
    extract_fields,
    fill_template,
    missing_fields,
)
from clipnest.text_compare import compare_text

MAX_IMAGE_SIZE_BYTES = 20 * 1024 * 1024
MAX_BUNDLE_IMPORT_BYTES = 64 * 1024 * 1024
MAX_BUNDLE_INDEX_BYTES = 32 * 1024 * 1024
MAX_BUNDLE_RECORDS = 10_000


class ClipInput(BaseModel):
    url: str | None = None
    title: str | None = None
    tags: list[str] = Field(default_factory=list)
    content: str | None = None
    language: str | None = None
    source_type: str = "web"
    send_to_inbox: bool = False
    notes: str = ""
    collection_id: int | None = None


class BulkClipItem(BaseModel):
    url: str | None = None
    title: str | None = None


class BulkClipInput(BaseModel):
    items: list[BulkClipItem] = Field(default_factory=list)


class ClipUpdate(BaseModel):
    title: str | None = None
    tags: list[str] | None = None
    notes: str | None = None
    content: str | None = None
    language: str | None = None
    collection_id: int | None = None


class CollectionInput(BaseModel):
    name: str


class SavedSearchInput(BaseModel):
    name: StrictStr
    filters: dict[str, object] = Field(default_factory=dict)


class CollectionOrderInput(BaseModel):
    clip_ids: list[int]


class ArchiveClipsInput(BaseModel):
    clip_ids: list[int]
    archived: bool


class LinkHealthInput(BaseModel):
    clip_ids: list[int]


class DuplicateMergeInput(BaseModel):
    url: str
    keep_id: int
    clip_ids: list[int]
    title: str
    notes: str


class ClipFavoriteInput(BaseModel):
    favorited: bool


class HighlightInput(BaseModel):
    text: str
    annotation: str = ""
    start_offset: int | None = None
    end_offset: int | None = None
    prefix: str = ""
    suffix: str = ""


class SnippetTemplateInput(BaseModel):
    name: str
    body: str
    source_clip_id: int | None = None


class SnippetTemplateFromClipInput(BaseModel):
    name: str | None = None
    body: str | None = None


class SnippetTemplateRenderInput(BaseModel):
    values: dict[str, str] = Field(default_factory=dict)


class SnippetTemplateClipInput(BaseModel):
    values: dict[str, str] = Field(default_factory=dict)
    title: str | None = None
    collection_id: int | None = None


class ImageTextInput(BaseModel):
    corrected_ocr_text: str


class TextCompareInput(BaseModel):
    left_text: str
    right_text: str
    ignore_whitespace: bool = False


class BundleExportInput(BaseModel):
    clip_ids: list[int] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    template_ids: list[int] = Field(default_factory=list)
    all_snippets: bool = False
    format: str = "markdown"


class SnippetGalleryInput(BaseModel):
    clip_ids: list[int] = Field(default_factory=list)


class BookmarkImportInput(BaseModel):
    html: str | None = None
    json_backup: dict[str, object] | None = None
    folder_mode: Literal["collections", "tags"] = "tags"
    duplicate_mode: Literal["skip", "update"] = "skip"


def parse_bookmark_import_source(payload: BookmarkImportInput):
    if payload.html is not None and payload.json_backup is not None:
        raise HTTPException(
            status_code=422,
            detail="Provide either html or json_backup, not both",
        )
    if payload.json_backup is not None:
        source = json.dumps(payload.json_backup, ensure_ascii=False)
        try:
            return parse_bookmark_json_entries(source)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
    if payload.html is not None:
        if payload.duplicate_mode == "update":
            raise HTTPException(
                status_code=422,
                detail="HTML 书签导入仅支持跳过重复项，不支持更新已有剪藏；请使用 duplicate_mode=skip。",
            )
        return parse_bookmark_entries(payload.html)
    raise HTTPException(
        status_code=422,
        detail="Either html or json_backup is required",
    )


def bookmark_import_tags(bookmark, payload: BookmarkImportInput) -> list[str]:
    folder_name = " / ".join(bookmark.folder_path)
    if payload.json_backup is None:
        return [folder_name] if folder_name else []
    if payload.folder_mode == "collections":
        return list(bookmark.tags)
    tags = list(bookmark.tags)
    if folder_name and folder_name not in tags:
        tags.append(folder_name)
    return tags


class SnippetMarkdownImportInput(BaseModel):
    markdown: str


def parse_bundle_import_records(content: bytes, filename: str) -> list[object]:
    """Read a JSON bundle index from a standalone file or a ZIP archive."""
    if not content:
        raise ValueError("合集文件不能为空")
    if len(content) > MAX_BUNDLE_IMPORT_BYTES:
        raise ValueError("合集文件不能超过 64 MiB")
    suffix = Path(filename).suffix.casefold()
    try:
        if suffix == ".zip":
            with zipfile.ZipFile(BytesIO(content)) as archive:
                index_files = [
                    item for item in archive.infolist() if item.filename == "索引.json"
                ]
                if not index_files:
                    raise ValueError("ZIP 合集中缺少索引.json")
                if len(index_files) != 1:
                    raise ValueError("ZIP 合集不能包含重复的索引.json")
                if index_files[0].file_size > MAX_BUNDLE_INDEX_BYTES:
                    raise ValueError("合集索引不能超过 32 MiB")
                index_data = archive.read(index_files[0])
        elif suffix == ".json":
            if len(content) > MAX_BUNDLE_INDEX_BYTES:
                raise ValueError("合集索引不能超过 32 MiB")
            index_data = content
        else:
            raise ValueError("合集文件必须是 ZIP 或 JSON 格式")
        index = json.loads(index_data.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError, zipfile.BadZipFile) as error:
        raise ValueError("无法读取合集索引，请检查 ZIP 或 JSON 文件") from error
    except (OSError, RuntimeError) as error:
        raise ValueError("无法读取 ZIP 合集索引") from error

    if not isinstance(index, dict) or not isinstance(index.get("收藏内容"), list):
        raise ValueError("合集索引必须包含收藏内容数组")
    records = index["收藏内容"]
    if len(records) > MAX_BUNDLE_RECORDS:
        raise ValueError("合集最多支持导入 10000 条内容")
    return records


async def read_bundle_import_records(request: Request, filename: str) -> list[object]:
    content = bytearray()
    async for chunk in request.stream():
        if len(content) + len(chunk) > MAX_BUNDLE_IMPORT_BYTES:
            raise HTTPException(status_code=413, detail="合集文件不能超过 64 MiB")
        content.extend(chunk)
    try:
        return parse_bundle_import_records(bytes(content), filename)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


def prepare_bundle_import_record(record: object) -> tuple[dict[str, object] | None, str]:
    """Normalize supported code records and derive IDs for older JSON exports."""
    if not isinstance(record, dict):
        return None, "unsupported"

    title = record.get("标题", record.get("title"))
    display_title = title.strip() if isinstance(title, str) else ""
    kind = record.get("类型", record.get("kind", record.get("source_type", "")))
    normalized_kind = str(kind).strip().casefold().replace(" ", "_").replace("-", "_")
    if normalized_kind not in {"代码片段", "code", "code_snippet"}:
        return None, "unsupported"

    content = record.get("正文", record.get("content"))
    language = record.get("language", record.get("语言", ""))
    tags = record.get("标签", record.get("tags", []))
    url = record.get("链接", record.get("url", ""))
    notes = record.get("备注", record.get("notes", ""))
    favorited = record.get("favorited", record.get("已收藏"))
    if (
        not display_title
        or not isinstance(content, str)
        or not isinstance(language, str)
        or not isinstance(tags, list)
        or any(not isinstance(tag, str) for tag in tags)
        or not isinstance(url, str)
        or not isinstance(notes, str)
        or (favorited is not None and not isinstance(favorited, bool))
    ):
        return None, "unsupported"

    normalized_language = language.strip() or None
    normalized_tags = [tag.strip() for tag in tags if tag.strip()]
    bundle_id = record.get("bundle_id")
    if bundle_id is None or bundle_id == "":
        identity = {
            "title": display_title,
            "url": url.strip(),
            "content": content,
            "language": normalized_language,
            "tags": sorted(normalized_tags, key=str.casefold),
            "notes": notes.strip(),
        }
        identity_json = json.dumps(
            identity, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        bundle_id = str(
            uuid.uuid5(uuid.NAMESPACE_URL, f"clipnest-bundle:{identity_json}")
        )
    elif not isinstance(bundle_id, str):
        return None, "unsupported"

    try:
        bundle_id = str(uuid.UUID(bundle_id))
    except (ValueError, AttributeError):
        return None, "unsupported"

    return {
        "bundle_id": bundle_id,
        "title": display_title,
        "content": content,
        "language": normalized_language,
        "tags": normalized_tags,
        "url": url,
        "notes": notes,
        "favorited": favorited,
    }, "ready"


def create_app(database_path: str | os.PathLike[str] | None = None) -> FastAPI:
    """Build an app without opening the SQLite database until its first request."""
    app = FastAPI(title="ClipNest", description="本地剪藏与收藏集管理")
    static_dir = Path(__file__).parent / "static"
    bookmark_import_lock = RLock()

    def get_store(request: Request) -> CollectionStore:
        store = getattr(request.app.state, "collection_store", None)
        if store is None:
            selected_path = database_path or os.environ.get(
                "CLIPNEST_DB_PATH", "clipnest.sqlite3"
            )
            store = CollectionStore(selected_path)
            request.app.state.collection_store = store
        return store

    def get_snapshot_store(
        request: Request, store: CollectionStore = Depends(get_store)
    ) -> SnapshotStore:
        snapshot_store = getattr(request.app.state, "snapshot_store", None)
        if snapshot_store is None:
            snapshot_store = SnapshotStore(store.database_path)
            request.app.state.snapshot_store = snapshot_store
        return snapshot_store

    def get_template_store(
        request: Request, store: CollectionStore = Depends(get_store)
    ) -> SnippetTemplateStore:
        template_store = getattr(request.app.state, "snippet_template_store", None)
        if template_store is None:
            template_store = SnippetTemplateStore(store.database_path)
            request.app.state.snippet_template_store = template_store
        return template_store

    def resolve_bundle_clip_ids(
        payload: BundleExportInput, store: CollectionStore
    ) -> list[int]:
        """Resolve selected or complete-library code snippets for export."""
        if payload.all_snippets:
            return [
                int(clip["id"])
                for clip in store.list_clips()
                if str(clip.get("source_type", ""))
                .strip()
                .casefold()
                .replace("-", "_")
                .replace(" ", "_")
                in {"code", "code_snippet"}
            ]
        if payload.clip_ids or not payload.tags:
            return list(payload.clip_ids)
        requested_tags = [tag.strip() for tag in payload.tags if tag.strip()]
        if not requested_tags:
            return []
        return [
            int(clip["id"])
            for clip in store.list_clips(tags=requested_tags)
            if str(clip.get("source_type", "")).lower().replace("-", "_").replace(" ", "_")
            in {"code", "code_snippet"}
        ]

    def list_filtered_clips(
        store: CollectionStore,
        *,
        collection: int | None = None,
        tag: str | None = None,
        tags: list[str] | None = None,
        source: str | None = None,
        q: str | None = None,
        snippet_q: str | None = None,
        language: str | None = None,
        archived: str = "all",
        favorited_only: bool = False,
    ) -> list[dict]:
        parsed_tags = [
            value.strip()
            for raw_value in (tags or [])
            for value in raw_value.split(",")
            if value.strip()
        ]
        return store.list_clips(
            collection_id=collection,
            tag=tag,
            tags=parsed_tags or None,
            source=source,
            query=q,
            snippet_query=snippet_q,
            language=language,
            archived=archived,
            favorited_only=favorited_only,
        )

    def normalize_saved_search_filters(filters: dict[str, object]) -> dict[str, object]:
        allowed_filters = {
            "collection",
            "q",
            "snippet_q",
            "tags",
            "source",
            "language",
            "archived",
            "favorited_only",
        }
        unknown_filters = filters.keys() - allowed_filters
        if unknown_filters:
            raise ValueError(
                "不支持的筛选条件: " + ", ".join(sorted(unknown_filters))
            )

        normalized: dict[str, object] = {}
        for key, value in filters.items():
            if key == "collection":
                if value is None:
                    continue
                if type(value) is not int or value < 1:
                    raise ValueError("collection 必须是正整数")
            elif key in {"q", "snippet_q", "source", "language"}:
                if not isinstance(value, str):
                    raise ValueError(f"{key} 必须是字符串")
            elif key == "tags":
                if not isinstance(value, list) or any(
                    not isinstance(tag, str) for tag in value
                ):
                    raise ValueError("tags 必须是字符串数组")
            elif key == "archived":
                if not isinstance(value, str) or value not in {
                    "all",
                    "unarchived",
                    "archived",
                    "true",
                    "false",
                }:
                    raise ValueError("archived 必须是 all、unarchived 或 archived")
            elif key == "favorited_only" and not isinstance(value, bool):
                raise ValueError("favorited_only 必须是布尔值")
            normalized[key] = value
        return normalized

    def group_bookmarks_by_collection(
        clips: list[dict], store: CollectionStore
    ) -> list[tuple[str, list[dict]]]:
        collection_names = {
            int(collection["id"]): str(collection["name"])
            for collection in store.list_collections()
        }
        folders: dict[str, list[dict]] = {}
        for clip in clips:
            collection_ids = clip.get("collection_ids", [])
            folder_names = [
                collection_names[int(collection_id)]
                for collection_id in collection_ids
                if int(collection_id) in collection_names
            ]
            if not folder_names:
                folder_names = ["未分类"]
            for folder_name in folder_names:
                folders.setdefault(folder_name, []).append(clip)
        return list(folders.items())

    @app.post("/api/bundle-export/preview")
    def preview_bundle_export(
        payload: BundleExportInput,
        store: CollectionStore = Depends(get_store),
        templates: SnippetTemplateStore = Depends(get_template_store),
    ) -> dict:
        exporter = BundleExportService(store, templates)
        clip_ids = resolve_bundle_clip_ids(payload, store)
        return exporter.preview(
            clip_ids,
            payload.format,
            template_ids=[] if payload.all_snippets else payload.template_ids,
        )

    @app.post("/api/bundle-export/download")
    def download_bundle_export(
        payload: BundleExportInput,
        store: CollectionStore = Depends(get_store),
        templates: SnippetTemplateStore = Depends(get_template_store),
    ) -> Response:
        clip_ids = resolve_bundle_clip_ids(payload, store)
        if payload.tags and not clip_ids and not payload.template_ids:
            raise HTTPException(
                status_code=422,
                detail="没有找到符合所选标签的代码片段",
            )
        export_file = BundleExportService(store, templates).export(
            clip_ids,
            payload.format,
            template_ids=[] if payload.all_snippets else payload.template_ids,
        )
        return Response(
            content=export_file.content,
            media_type=export_file.media_type,
            headers={
                "Content-Disposition": (
                    "attachment; filename*=UTF-8''"
                    f"{quote(export_file.filename)}"
                )
            },
        )

    @app.post("/api/bundle-import/preview")
    async def preview_bundle_import(
        request: Request,
        filename: str = Query(...),
        store: CollectionStore = Depends(get_store),
    ) -> dict:
        records = await read_bundle_import_records(request, filename)

        items = []
        unsupported_count = 0
        seen_records: dict[str, dict[str, object]] = {}
        for record in records:
            prepared, status = prepare_bundle_import_record(record)
            title = ""
            if isinstance(record, dict):
                raw_title = record.get("标题", record.get("title", ""))
                title = raw_title if isinstance(raw_title, str) else ""
            if prepared is None:
                status = "unsupported"
                unsupported_count += 1
            else:
                try:
                    status, _ = store.inspect_bundle_clip(**prepared)
                    normalized = {
                        **prepared,
                        "tags": tuple(
                            sorted(
                                prepared["tags"],
                                key=lambda tag: (str(tag).casefold(), str(tag)),
                            )
                        ),
                    }
                    previous = seen_records.get(str(prepared["bundle_id"]))
                    if status == "ready" and previous is not None:
                        status = "skipped" if normalized == previous else "conflict"
                    seen_records.setdefault(str(prepared["bundle_id"]), normalized)
                except ValueError:
                    status = "unsupported"
                    unsupported_count += 1
            items.append({"title": title, "status": status})

        return {
            "count": len(items),
            "new_count": sum(item["status"] == "ready" for item in items),
            "duplicate_count": sum(item["status"] == "skipped" for item in items),
            "conflict_count": sum(item["status"] == "conflict" for item in items),
            "unsupported_count": unsupported_count,
            "items": items,
        }

    @app.post("/api/bundle-import/confirm")
    async def confirm_bundle_import(
        request: Request,
        filename: str = Query(...),
        store: CollectionStore = Depends(get_store),
    ) -> dict:
        records = await read_bundle_import_records(request, filename)

        items = []
        counts = {"imported": 0, "skipped": 0, "conflicts": 0, "unsupported": 0}
        for record in records:
            prepared, status = prepare_bundle_import_record(record)
            title = ""
            if isinstance(record, dict):
                raw_title = record.get("标题", record.get("title", ""))
                title = raw_title if isinstance(raw_title, str) else ""
            if prepared is None:
                counts["unsupported"] += 1
                items.append({"title": title, "status": "unsupported"})
                continue

            try:
                status, clip = store.import_code_clip(**prepared)
            except ValueError:
                counts["unsupported"] += 1
                items.append({"title": title, "status": "unsupported"})
                continue

            if status == "imported":
                counts["imported"] += 1
            elif status == "skipped":
                counts["skipped"] += 1
            else:
                counts["conflicts"] += 1
            items.append(
                {"id": clip["id"], "title": title, "status": status}
            )

        return {**counts, "items": items}

    @app.post("/api/snippet-gallery/download")
    def download_snippet_gallery(
        payload: SnippetGalleryInput,
        store: CollectionStore = Depends(get_store),
    ) -> Response:
        snippets = []
        seen_ids: set[int] = set()
        for clip_id in payload.clip_ids:
            if clip_id in seen_ids:
                continue
            seen_ids.add(clip_id)
            clip = store.get_clip(clip_id)
            source_type = (
                str(clip.get("source_type", ""))
                .strip()
                .casefold()
                .replace("-", "_")
                .replace(" ", "_")
            )
            if source_type in {"code", "code_snippet"}:
                snippets.append(clip)
        return Response(
            content=render_snippet_gallery(snippets),
            media_type="text/html",
            headers={
                "Content-Disposition": "attachment; filename=snippet-gallery.html"
            },
        )

    @app.post("/api/snippets/import-markdown")
    def import_markdown_snippets_route(
        payload: SnippetMarkdownImportInput,
        store: CollectionStore = Depends(get_store),
    ) -> dict:
        return import_markdown_snippets(payload.markdown, store)

    @app.post("/api/bookmark-import/preview")
    def preview_bookmark_import(
        payload: BookmarkImportInput,
        store: CollectionStore = Depends(get_store),
    ) -> dict:
        bookmarks = parse_bookmark_import_source(payload)
        matching_clips = (
            store.list_clips()
            if payload.json_backup is not None
            else store.list_clips_by_exact_urls(
                [bookmark.url for bookmark in bookmarks if bookmark.valid]
            )
        )
        existing_by_url: dict[str, list[dict[str, object]]] = {}
        for clip in matching_clips:
            existing_by_url.setdefault(str(clip["url"]), []).append(
                {
                    "id": int(clip["id"]),
                    "title": str(clip["title"]),
                    "url": str(clip["url"]),
                }
            )
        collection_by_name = (
            {
                str(collection["name"]).casefold(): collection
                for collection in store.list_collections()
            }
            if payload.folder_mode == "collections"
            else {}
        )
        seen_indices: dict[str, int] = {}
        preview_bookmarks = []
        invalid_bookmarks = []
        new_count = 0
        existing_count = 0
        file_duplicate_count = 0
        for index, bookmark in enumerate(bookmarks):
            if not bookmark.valid:
                invalid_bookmarks.append(
                    {
                        "index": index,
                        "title": bookmark.title,
                        "url": bookmark.url,
                        "description": bookmark.description,
                        "folders": list(bookmark.folder_path),
                        "tags": bookmark_import_tags(bookmark, payload),
                        "valid": False,
                        "duplicate": False,
                    }
                )
                continue
            existing_clips = existing_by_url.get(bookmark.url, [])
            duplicate_of_index = seen_indices.get(bookmark.url)
            if duplicate_of_index is not None:
                status = "file_duplicate"
                file_duplicate_count += 1
            elif existing_clips:
                status = "existing"
                existing_count += 1
            else:
                status = "new"
                new_count += 1
            seen_indices.setdefault(bookmark.url, index)
            folder_name = " / ".join(bookmark.folder_path)
            target_collection = None
            if payload.folder_mode == "collections" and folder_name:
                collection = collection_by_name.get(folder_name.casefold())
                target_collection = {
                    "id": int(collection["id"]) if collection else None,
                    "name": str(collection["name"]) if collection else folder_name,
                }
            preview_bookmarks.append(
                {
                    "index": index,
                    "title": bookmark.title,
                    "url": bookmark.url,
                    "description": bookmark.description,
                    "folders": list(bookmark.folder_path),
                    "tags": bookmark_import_tags(bookmark, payload),
                    "valid": True,
                    "duplicate": status != "new",
                    "status": status,
                    "existing_clips": existing_clips,
                    "duplicate_of_index": duplicate_of_index,
                    "target_collection": target_collection,
                }
            )
        valid_count = len(preview_bookmarks)
        invalid_count = len(invalid_bookmarks)
        duplicate_count = existing_count + file_duplicate_count
        importable_count = (
            valid_count
            if payload.duplicate_mode == "update"
            else new_count
        )
        return {
            "bookmarks": preview_bookmarks,
            "invalid_bookmarks": invalid_bookmarks,
            "count": valid_count,
            "valid_count": valid_count,
            "invalid_count": invalid_count,
            "total_count": valid_count + invalid_count,
            "importable_count": importable_count,
            "new_count": new_count,
            "existing_count": existing_count,
            "file_duplicate_count": file_duplicate_count,
            "duplicate_count": duplicate_count,
            "folder_mode": payload.folder_mode,
            "duplicate_mode": payload.duplicate_mode,
        }

    @app.post("/api/bookmark-import/confirm")
    def confirm_bookmark_import(
        payload: BookmarkImportInput,
        store: CollectionStore = Depends(get_store),
    ) -> dict:
        with bookmark_import_lock, store.transaction():
            bookmarks = parse_bookmark_import_source(payload)
            existing_by_url: dict[str, dict[str, object]] = {}
            matching_clips = (
                store.list_clips()
                if payload.json_backup is not None
                else store.list_clips_by_exact_urls(
                    [bookmark.url for bookmark in bookmarks if bookmark.valid]
                )
            )
            for clip in matching_clips:
                existing_by_url.setdefault(str(clip["url"]), clip)
            collection_by_name = {
                str(collection["name"]).casefold(): collection
                for collection in store.list_collections()
            }
            imported_clip_ids: list[int] = []
            updated_clip_ids: list[int] = []
            touched_collection_ids: set[int] = set()
            skipped_count = 0
            invalid_count = 0

            for bookmark in bookmarks:
                if not bookmark.valid:
                    invalid_count += 1
                    skipped_count += 1
                    continue

                existing_clip = existing_by_url.get(bookmark.url)
                if existing_clip is not None and payload.duplicate_mode == "skip":
                    skipped_count += 1
                    continue

                folder_name = " / ".join(bookmark.folder_path)
                collection_id = None
                tags = bookmark_import_tags(bookmark, payload)
                if payload.folder_mode == "collections" and folder_name:
                    collection = collection_by_name.get(folder_name.casefold())
                    if collection is None:
                        collection = store.create_collection(folder_name)
                        collection_by_name[folder_name.casefold()] = collection
                    collection_id = int(collection["id"])
                    touched_collection_ids.add(collection_id)

                if existing_clip is not None:
                    clip = store.update_clip(
                        int(existing_clip["id"]),
                        title=bookmark.title,
                        notes=bookmark.description,
                        tags=tags,
                        collection_id=collection_id,
                    )
                    updated_clip_ids.append(int(clip["id"]))
                else:
                    clip = store.create_clip(
                        url=bookmark.url,
                        title=bookmark.title,
                        tags=tags,
                        source_type="link",
                        notes=bookmark.description,
                        collection_id=collection_id,
                    )
                    imported_clip_ids.append(int(clip["id"]))
                existing_by_url[bookmark.url] = clip

            collections = [
                collection
                for collection in store.list_collections()
                if int(collection["id"]) in touched_collection_ids
            ]
            return {
                "imported_count": len(imported_clip_ids),
                "updated_count": len(updated_clip_ids),
                "skipped_count": skipped_count,
                "invalid_count": invalid_count,
                "clip_ids": imported_clip_ids,
                "updated_clip_ids": updated_clip_ids,
                "collections": collections,
            }

    @app.exception_handler(ValueError)
    async def invalid_input_handler(_: Request, exc: ValueError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=422)

    @app.exception_handler(TypeError)
    async def invalid_type_handler(_: Request, exc: TypeError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=422)

    @app.exception_handler(LookupError)
    async def missing_item_handler(_: Request, exc: LookupError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=404)

    @app.get("/", include_in_schema=False)
    def home() -> Response:
        index_file = static_dir / "index.html"
        if index_file.is_file():
            return FileResponse(index_file, media_type="text/html")
        return HTMLResponse("ClipNest 界面尚未安装", status_code=404)

    @app.get("/inbox", include_in_schema=False)
    def inbox_page() -> Response:
        return home()

    @app.get("/compare", include_in_schema=False)
    def compare_page() -> Response:
        return home()

    @app.post("/api/text-compare")
    def text_compare(payload: TextCompareInput) -> dict:
        return compare_text(
            payload.left_text,
            payload.right_text,
            ignore_whitespace=payload.ignore_whitespace,
        )

    @app.get("/api/clips")
    def list_clips(
        store: CollectionStore = Depends(get_store),
        collection: int | None = None,
        tag: str | None = None,
        tags: list[str] | None = Query(default=None),
        source: str | None = None,
        q: str | None = None,
        snippet_q: str | None = None,
        language: str | None = None,
        archived: str = "all",
        favorited_only: bool = False,
    ) -> list[dict]:
        return list_filtered_clips(
            store,
            collection=collection,
            tag=tag,
            tags=tags,
            source=source,
            q=q,
            snippet_q=snippet_q,
            language=language,
            archived=archived,
            favorited_only=favorited_only,
        )

    @app.post("/api/saved-searches", status_code=201)
    def create_saved_search(
        payload: SavedSearchInput, store: CollectionStore = Depends(get_store)
    ) -> dict:
        name = payload.name.strip()
        if not name:
            raise HTTPException(status_code=422, detail="名称不能为空")
        try:
            filters = normalize_saved_search_filters(payload.filters)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        return store.create_saved_search(name, filters)

    @app.get("/api/saved-searches")
    def list_saved_searches(
        store: CollectionStore = Depends(get_store),
    ) -> list[dict]:
        return store.list_saved_searches()

    @app.get("/api/saved-searches/{saved_search_id}")
    def get_saved_search(
        saved_search_id: int, store: CollectionStore = Depends(get_store)
    ) -> dict:
        saved_search = store.get_saved_search(saved_search_id)
        if saved_search is None:
            raise HTTPException(status_code=404, detail="找不到已保存的搜索")
        return saved_search

    @app.get("/api/clips/bookmarks.html")
    def export_filtered_bookmarks(
        store: CollectionStore = Depends(get_store),
        collection: int | None = None,
        tag: str | None = None,
        tags: list[str] | None = Query(default=None),
        source: str | None = None,
        q: str | None = None,
        snippet_q: str | None = None,
        language: str | None = None,
        archived: str = "all",
        favorited_only: bool = False,
    ) -> Response:
        clips = list_filtered_clips(
            store,
            collection=collection,
            tag=tag,
            tags=tags,
            source=source,
            q=q,
            snippet_q=snippet_q,
            language=language,
            archived=archived,
            favorited_only=favorited_only,
        )
        folders = group_bookmarks_by_collection(clips, store)
        html, invalid_count = export_bookmark_folders(folders)
        folder_entry_count = sum(len(folder_clips) for _, folder_clips in folders)
        if invalid_count >= folder_entry_count:
            raise HTTPException(
                status_code=422,
                detail="当前筛选结果中没有可导出的有效网页链接",
            )

        filename = "当前筛选结果.html"
        return Response(
            content=html,
            media_type="text/html; charset=utf-8",
            headers={
                "Content-Disposition": (
                    "attachment; filename*=UTF-8''"
                    f"{quote(filename, safe='')}"
                ),
                "X-ClipNest-Invalid-URL-Count": str(invalid_count),
            },
        )

    @app.get("/api/clips/bookmarks.json")
    def export_filtered_bookmarks_json(
        store: CollectionStore = Depends(get_store),
        collection: int | None = None,
        tag: str | None = None,
        tags: list[str] | None = Query(default=None),
        source: str | None = None,
        q: str | None = None,
        snippet_q: str | None = None,
        language: str | None = None,
        archived: str = "all",
        favorited_only: bool = False,
    ) -> Response:
        clips = list_filtered_clips(
            store,
            collection=collection,
            tag=tag,
            tags=tags,
            source=source,
            q=q,
            snippet_q=snippet_q,
            language=language,
            archived=archived,
            favorited_only=favorited_only,
        )
        folders = group_bookmarks_by_collection(clips, store)
        content, invalid_count = export_bookmark_folders_json(folders)
        folder_entry_count = sum(len(folder_clips) for _, folder_clips in folders)
        if invalid_count >= folder_entry_count:
            raise HTTPException(
                status_code=422,
                detail="当前筛选结果中没有可导出的有效网页链接",
            )

        filename = "当前筛选结果.json"
        return Response(
            content=content,
            media_type="application/json; charset=utf-8",
            headers={
                "Content-Disposition": (
                    "attachment; filename*=UTF-8''"
                    f"{quote(filename, safe='')}"
                ),
                "X-ClipNest-Invalid-URL-Count": str(invalid_count),
            },
        )

    @app.get("/api/clips/duplicates")
    def list_duplicate_clips(
        store: CollectionStore = Depends(get_store),
    ) -> dict:
        groups = store.list_duplicate_groups()
        return {
            "groups": groups,
            "duplicate_count": sum(group["count"] for group in groups),
        }

    @app.post("/api/clips/duplicates/merge")
    def merge_duplicate_clips(
        payload: DuplicateMergeInput,
        store: CollectionStore = Depends(get_store),
    ) -> dict:
        try:
            clip, merged_ids = store.merge_duplicate_clips(
                payload.url,
                payload.keep_id,
                payload.clip_ids,
                payload.title,
                payload.notes,
            )
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        return {"clip": clip, "merged_ids": merged_ids}

    @app.post("/api/clips/archive")
    def archive_clips(
        payload: ArchiveClipsInput,
        store: CollectionStore = Depends(get_store),
    ) -> dict:
        if not payload.clip_ids:
            raise HTTPException(status_code=400, detail="请至少选择一条剪藏")
        return store.archive_clips(payload.clip_ids, payload.archived)

    @app.post("/api/clips/link-health")
    def check_selected_clip_links(
        payload: LinkHealthInput,
        store: CollectionStore = Depends(get_store),
    ) -> dict:
        results = []
        seen_ids: set[int] = set()
        for clip_id in payload.clip_ids:
            if clip_id in seen_ids:
                continue
            seen_ids.add(clip_id)
            try:
                clip = store.get_clip(clip_id)
            except (LookupError, ValueError):
                continue

            raw_url = clip.get("url")
            url = raw_url.strip() if isinstance(raw_url, str) else ""
            if not url:
                continue

            check_result = check_url_accessibility(url)
            raw_status_code = check_result.get("status_code")
            status_code = (
                int(raw_status_code) if raw_status_code is not None else None
            )
            raw_error = check_result.get("error")
            results.append(
                {
                    "id": int(clip["id"]),
                    "title": str(clip.get("title") or ""),
                    "url": url,
                    "accessible": bool(check_result.get("accessible")),
                    "status_code": status_code,
                    "error": raw_error if isinstance(raw_error, str) else None,
                }
            )

        failed_results = [result for result in results if not result["accessible"]]
        failed_csv_buffer = StringIO(newline="")
        failed_csv_writer = csv.writer(failed_csv_buffer, lineterminator="\r\n")
        failed_csv_writer.writerow(["标题", "网址", "状态码", "错误原因"])
        for result in failed_results:
            failed_csv_writer.writerow(
                [
                    result["title"],
                    result["url"],
                    result["status_code"] if result["status_code"] is not None else "",
                    result["error"] or "",
                ]
            )

        return {
            "checked_count": len(results),
            "failed_count": len(failed_results),
            "results": results,
            "failed_csv": "\ufeff" + failed_csv_buffer.getvalue(),
        }

    @app.post("/api/clips/bulk")
    def create_clips_bulk(
        payload: BulkClipInput, store: CollectionStore = Depends(get_store)
    ) -> dict:
        existing_clips = {
            str(clip["url"]): clip
            for clip in store.list_clips()
            if clip.get("url")
        }
        results = []
        created_count = 0
        duplicate_count = 0
        invalid_count = 0

        for item in payload.items:
            url = item.url.strip() if isinstance(item.url, str) else ""
            if not url:
                results.append(
                    {
                        "url": item.url,
                        "status": "invalid",
                        "error": "请输入有效的 http 或 https 链接",
                    }
                )
                invalid_count += 1
                continue

            existing_clip = existing_clips.get(url)
            if existing_clip is not None:
                results.append(
                    {"url": item.url, "status": "duplicate", "clip": existing_clip}
                )
                duplicate_count += 1
                continue

            try:
                clip = store.create_clip(url=url, title=item.title)
            except ValueError as error:
                results.append(
                    {"url": item.url, "status": "invalid", "error": str(error)}
                )
                invalid_count += 1
                continue

            existing_clips[str(clip["url"])] = clip
            results.append({"url": item.url, "status": "created", "clip": clip})
            created_count += 1

        return {
            "results": results,
            "created_count": created_count,
            "duplicate_count": duplicate_count,
            "invalid_count": invalid_count,
        }

    @app.get("/api/inbox")
    def list_inbox(store: CollectionStore = Depends(get_store)) -> dict:
        clips = store.list_inbox()
        return {"count": len(clips), "clips": clips}

    @app.get("/api/templates")
    def list_templates(
        q: str | None = None,
        templates: SnippetTemplateStore = Depends(get_template_store),
    ) -> list[dict]:
        return templates.list_templates(query=q)

    @app.post("/api/templates", status_code=201)
    def create_template(
        payload: SnippetTemplateInput,
        templates: SnippetTemplateStore = Depends(get_template_store),
        store: CollectionStore = Depends(get_store),
    ) -> dict:
        if payload.source_clip_id is not None:
            store.get_clip(payload.source_clip_id)
        return templates.create_template(
            payload.name,
            payload.body,
            source_clip_id=payload.source_clip_id,
        )

    @app.get("/api/templates/{template_id}")
    def get_template(
        template_id: int,
        templates: SnippetTemplateStore = Depends(get_template_store),
    ) -> dict:
        return templates.get_template(template_id)

    @app.put("/api/templates/{template_id}")
    def update_template(
        template_id: int,
        payload: SnippetTemplateInput,
        templates: SnippetTemplateStore = Depends(get_template_store),
    ) -> dict:
        return templates.update_template(template_id, payload.name, payload.body)

    @app.post("/api/templates/{template_id}/render")
    def render_template(
        template_id: int,
        payload: SnippetTemplateRenderInput,
        templates: SnippetTemplateStore = Depends(get_template_store),
    ) -> dict:
        template = templates.get_template(template_id)
        fields = extract_fields(template["body"])
        return {
            "text": fill_template(template["body"], payload.values),
            "fields": fields,
            "missing": missing_fields(template["body"], payload.values),
        }

    @app.post("/api/templates/{template_id}/clips", status_code=201)
    def save_rendered_template(
        template_id: int,
        payload: SnippetTemplateClipInput,
        templates: SnippetTemplateStore = Depends(get_template_store),
        store: CollectionStore = Depends(get_store),
    ) -> dict:
        template = templates.get_template(template_id)
        missing = missing_fields(template["body"], payload.values)
        if missing:
            raise ValueError(f"请先填写：{'、'.join(missing)}。")
        text = fill_template(template["body"], payload.values)
        if not text.strip():
            raise ValueError("生成内容不能为空")
        return store.create_clip(
            title=(payload.title or template["name"]).strip(),
            content=text,
            source_type="text",
            collection_id=payload.collection_id,
        )

    @app.post("/api/clips/{clip_id}/template", status_code=201)
    def create_template_from_clip(
        clip_id: int,
        payload: SnippetTemplateFromClipInput,
        templates: SnippetTemplateStore = Depends(get_template_store),
        store: CollectionStore = Depends(get_store),
    ) -> dict:
        clip = store.get_clip(clip_id)
        body = payload.body
        if body is None:
            body = str(clip.get("content") or "")
            if not body:
                body = str(clip.get("notes") or "")
            if not body:
                body = str(clip.get("title") or "").strip()
        name = (payload.name or str(clip.get("title") or "")).strip()
        if not name:
            name = "未命名模板"
        return templates.create_template(
            name,
            body,
            source_clip_id=clip_id,
        )

    @app.post("/api/clips", status_code=201)
    def create_clip(
        payload: ClipInput, store: CollectionStore = Depends(get_store)
    ) -> dict:
        return store.create_clip(
            url=payload.url,
            title=payload.title,
            tags=payload.tags,
            content=payload.content,
            language=payload.language,
            source_type=payload.source_type,
            send_to_inbox=payload.send_to_inbox,
            notes=payload.notes,
            collection_id=payload.collection_id,
        )

    @app.post("/api/clips/images", status_code=201)
    async def create_image_clip(
        request: Request,
        store: CollectionStore = Depends(get_store),
    ) -> dict:
        mime_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        supported_types = {
            "image/bmp",
            "image/gif",
            "image/jpeg",
            "image/png",
            "image/tiff",
            "image/webp",
        }
        if mime_type not in supported_types:
            raise HTTPException(
                status_code=415,
                detail="请上传 PNG、JPEG、WebP、GIF、BMP 或 TIFF 图片。",
            )
        content_length = request.headers.get("content-length")
        if (
            content_length
            and content_length.isdigit()
            and int(content_length) > MAX_IMAGE_SIZE_BYTES
        ):
            raise HTTPException(status_code=413, detail="图片不能超过 20 MB。")
        image_data = bytearray()
        async for chunk in request.stream():
            if len(image_data) + len(chunk) > MAX_IMAGE_SIZE_BYTES:
                raise HTTPException(status_code=413, detail="图片不能超过 20 MB。")
            image_data.extend(chunk)
        if not image_data:
            raise HTTPException(status_code=422, detail="图片内容不能为空。")

        filename = unquote(request.headers.get("x-filename", "").strip()) or "图片"
        title = unquote(request.headers.get("x-title", "").strip()) or filename
        return store.create_image_clip(
            title=title,
            image_data=bytes(image_data),
            mime_type=mime_type,
            filename=filename,
        )

    @app.get("/api/clips/{clip_id}/image")
    def get_clip_image(
        clip_id: int, store: CollectionStore = Depends(get_store)
    ) -> Response:
        image = store.get_clip_image(clip_id)
        return Response(content=image["image_data"], media_type=image["mime_type"])

    @app.get("/api/clips/{clip_id}/image-text")
    def get_image_text(
        clip_id: int, store: CollectionStore = Depends(get_store)
    ) -> dict:
        if store.get_clip(clip_id)["source_type"] != "image":
            raise LookupError("这条剪藏没有图片")
        return store.get_image_text(clip_id)

    @app.put("/api/clips/{clip_id}/image-text")
    def update_image_text(
        clip_id: int,
        payload: ImageTextInput,
        store: CollectionStore = Depends(get_store),
    ) -> dict:
        if store.get_clip(clip_id)["source_type"] != "image":
            raise LookupError("这条剪藏没有图片")
        return store.update_image_text(
            clip_id, corrected_ocr_text=payload.corrected_ocr_text
        )

    @app.post("/api/clips/{clip_id}/recognize")
    def recognize_clip_image(
        clip_id: int, store: CollectionStore = Depends(get_store)
    ) -> dict:
        image = store.get_clip_image(clip_id)
        try:
            raw_text = recognize_image(image["image_data"])
        except ImageTextError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return store.update_image_text(clip_id, raw_ocr_text=raw_text)

    @app.get("/api/clips/{clip_id}/similar")
    def list_similar_clips(
        clip_id: int, store: CollectionStore = Depends(get_store)
    ) -> list[dict]:
        clip = store.get_clip(clip_id)
        return store.find_similar_clips(
            str(clip.get("content") or ""), exclude_clip_id=clip_id
        )

    @app.get("/api/clips/{clip_id}")
    def get_clip(
        clip_id: int, store: CollectionStore = Depends(get_store)
    ) -> dict:
        return store.get_clip(clip_id)

    @app.get("/api/clips/{clip_id}/versions")
    def list_clip_versions(
        clip_id: int, store: CollectionStore = Depends(get_store)
    ) -> list[dict]:
        return store.list_clip_versions(clip_id)

    @app.get("/api/clips/{clip_id}/versions/{version_id}/diff")
    def get_clip_version_diff(
        clip_id: int,
        version_id: int,
        store: CollectionStore = Depends(get_store),
    ) -> dict:
        version = store.get_clip_version(clip_id, version_id)
        current = store.get_clip(clip_id)
        diff = "".join(
            unified_diff(
                str(version.get("content") or "").splitlines(keepends=True),
                str(current.get("content") or "").splitlines(keepends=True),
                fromfile="version",
                tofile="current",
            )
        )
        return {"version": version, "current": current, "diff": diff}

    @app.post("/api/clips/{clip_id}/versions/{version_id}/restore")
    def restore_clip_version(
        clip_id: int,
        version_id: int,
        store: CollectionStore = Depends(get_store),
    ) -> dict:
        return store.restore_clip_version(clip_id, version_id)

    @app.patch("/api/clips/{clip_id}/favorite")
    def set_clip_favorite(
        clip_id: int,
        payload: ClipFavoriteInput,
        store: CollectionStore = Depends(get_store),
    ) -> dict:
        clip = store.get_clip(clip_id)
        source_type = (
            str(clip.get("source_type", ""))
            .strip()
            .casefold()
            .replace("-", "_")
            .replace(" ", "_")
        )
        if source_type not in {"code", "code_snippet"}:
            raise HTTPException(status_code=400, detail="只有代码片段可以收藏")
        return store.set_clip_favorite(clip_id, payload.favorited)

    @app.get("/api/clips/{clip_id}/snapshot")
    def get_clip_snapshot(
        clip_id: int,
        store: CollectionStore = Depends(get_store),
        snapshots: SnapshotStore = Depends(get_snapshot_store),
    ) -> dict | None:
        store.get_clip(clip_id)
        return snapshots.load_snapshot(clip_id)

    @app.get("/clips/{clip_id}/read", include_in_schema=False)
    def read_clip(clip_id: int, store: CollectionStore = Depends(get_store)) -> Response:
        store.get_clip(clip_id)
        reader_file = Path(__file__).parent / "reading_highlights" / "reader.html"
        return FileResponse(reader_file, media_type="text/html")

    @app.get("/api/clips/{clip_id}/highlights")
    def list_clip_highlights(
        clip_id: int, store: CollectionStore = Depends(get_store)
    ) -> list[dict]:
        return store.list_highlights(clip_id)

    @app.post("/api/clips/{clip_id}/highlights", status_code=201)
    def create_clip_highlight(
        clip_id: int,
        payload: HighlightInput,
        store: CollectionStore = Depends(get_store),
    ) -> dict:
        return store.create_highlight(
            clip_id,
            selected_text=payload.text,
            annotation=payload.annotation,
            start_offset=payload.start_offset,
            end_offset=payload.end_offset,
            prefix=payload.prefix,
            suffix=payload.suffix,
        )

    @app.delete("/api/clips/{clip_id}/highlights/{highlight_id}", status_code=204)
    def delete_clip_highlight(
        clip_id: int,
        highlight_id: int,
        store: CollectionStore = Depends(get_store),
    ) -> Response:
        store.delete_highlight(clip_id, highlight_id)
        return Response(status_code=204)

    @app.get("/api/collections/{collection_id}/highlights")
    def list_collection_highlights(
        collection_id: int, store: CollectionStore = Depends(get_store)
    ) -> list[dict]:
        return store.list_collection_highlights(collection_id)

    @app.get("/api/collections/{collection_id}/bookmarks.html")
    def export_collection_bookmarks(
        collection_id: int,
        store: CollectionStore = Depends(get_store),
        clip_ids: list[int] | None = Query(default=None),
        include_descendants: bool = False,
    ) -> Response:
        collection = store.get_collection(collection_id)
        collection_name = str(collection["name"])
        collections = store.list_collections()
        scoped_collections = [
            item
            for item in collections
            if int(item["id"]) == collection_id
            or (
                include_descendants
                and str(item["name"]).startswith(f"{collection_name} / ")
            )
        ]
        scoped_names = {
            int(item["id"]): str(item["name"]) for item in scoped_collections
        }
        folders: dict[str, list[dict]] = {}
        for scoped_collection in scoped_collections:
            membership_id = int(scoped_collection["id"])
            collection_clips = store.get_collection(membership_id)["clips"]
            folders[scoped_names[membership_id]] = collection_clips

        clips = [clip for folder_clips in folders.values() for clip in folder_clips]
        if clip_ids is not None:
            selected_ids = set(clip_ids)
            scoped_clip_ids = {int(clip["id"]) for clip in clips}
            if not selected_ids.issubset(scoped_clip_ids):
                raise ValueError("所选剪藏不属于该收藏集")
            folders = {
                folder_name: [
                    clip for clip in folder_clips
                    if int(clip["id"]) in selected_ids
                ]
                for folder_name, folder_clips in folders.items()
            }
            clips = [
                clip for folder_clips in folders.values() for clip in folder_clips
            ]
        html, invalid_count = export_bookmark_folders(list(folders.items()))
        folder_entry_count = sum(len(folder_clips) for folder_clips in folders.values())
        if invalid_count >= folder_entry_count:
            raise HTTPException(
                status_code=422,
                detail=(
                    "该收藏集及其子收藏集没有可导出的有效网页链接"
                    if include_descendants
                    else "该收藏集没有可导出的有效网页链接"
                ),
            )

        filename = f"{collection_name}.html"
        return Response(
            content=html,
            media_type="text/html; charset=utf-8",
            headers={
                "Content-Disposition": (
                    "attachment; filename*=UTF-8''"
                    f"{quote(filename, safe='')}"
                ),
                "X-ClipNest-Invalid-URL-Count": str(invalid_count),
            },
        )

    @app.get("/api/collections/{collection_id}/bookmarks.json")
    def export_collection_bookmarks_json(
        collection_id: int,
        store: CollectionStore = Depends(get_store),
        clip_ids: list[int] | None = Query(default=None),
    ) -> Response:
        collection = store.get_collection(collection_id)
        clips = collection["clips"]
        if clip_ids is not None:
            selected_ids = set(clip_ids)
            collection_clip_ids = {int(clip["id"]) for clip in clips}
            if not selected_ids.issubset(collection_clip_ids):
                raise ValueError("所选剪藏不属于该收藏集")
            clips = [clip for clip in clips if int(clip["id"]) in selected_ids]
        content, invalid_count = export_bookmarks_json(
            str(collection["name"]), clips
        )
        if invalid_count >= len(clips):
            raise HTTPException(
                status_code=422,
                detail="该收藏集没有可导出的有效网页链接",
            )

        filename = f"{collection['name']}.json"
        return Response(
            content=content,
            media_type="application/json; charset=utf-8",
            headers={
                "Content-Disposition": (
                    "attachment; filename*=UTF-8''"
                    f"{quote(filename, safe='')}"
                ),
                "X-ClipNest-Invalid-URL-Count": str(invalid_count),
            },
        )

    @app.get("/api/collections/{collection_id}/markdown")
    def export_collection_markdown(
        collection_id: int,
        store: CollectionStore = Depends(get_store),
        clip_ids: list[int] | None = Query(default=None),
    ) -> Response:
        collection = store.get_collection(collection_id)
        clips = collection["clips"]
        if clip_ids is not None:
            selected_ids = set(clip_ids)
            collection_clip_ids = {int(clip["id"]) for clip in clips}
            if not selected_ids.issubset(collection_clip_ids):
                raise ValueError("所选剪藏不属于该收藏集")
            clips = [clip for clip in clips if int(clip["id"]) in selected_ids]
        if not clips:
            raise HTTPException(
                status_code=422,
                detail="该收藏集没有可导出的内容",
            )

        exported = BundleExportService(store).export(
            [int(clip["id"]) for clip in clips], "markdown"
        )
        filename = f"{collection['name']}.md"
        return Response(
            content=exported.content,
            media_type="text/markdown; charset=utf-8",
            headers={
                "Content-Disposition": (
                    "attachment; filename*=UTF-8''"
                    f"{quote(filename, safe='')}"
                )
            },
        )

    @app.get("/api/bookmarks.html")
    def export_selected_bookmarks(
        clip_ids: list[int] | None = Query(default=None),
        store: CollectionStore = Depends(get_store),
    ) -> Response:
        clips_by_id = {int(clip["id"]): clip for clip in store.list_clips()}
        if clip_ids is not None:
            selected_ids = list(dict.fromkeys(clip_ids))
            if any(clip_id not in clips_by_id for clip_id in selected_ids):
                raise ValueError("所选剪藏不存在")
            clips = [clips_by_id[clip_id] for clip_id in selected_ids]
        else:
            clips = list(clips_by_id.values())

        folders = group_bookmarks_by_collection(clips, store)
        html, invalid_count = export_bookmark_folders(folders)
        folder_entry_count = sum(len(folder_clips) for _, folder_clips in folders)
        if invalid_count >= folder_entry_count:
            raise HTTPException(
                status_code=422,
                detail=(
                    "所选剪藏中没有可导出的有效网页链接"
                    if clip_ids is not None
                    else "收藏库中没有可导出的有效网页链接"
                ),
            )

        return Response(
            content=html,
            media_type="text/html; charset=utf-8",
            headers={
                "Content-Disposition": (
                    "attachment; filename=bookmarks-all.html"
                    if clip_ids is None
                    else "attachment; filename=bookmarks-selected.html"
                ),
                "X-ClipNest-Invalid-URL-Count": str(invalid_count),
            },
        )

    @app.get("/api/bookmarks.json")
    def export_selected_bookmarks_json(
        clip_ids: list[int] = Query(),
        store: CollectionStore = Depends(get_store),
    ) -> Response:
        selected_ids = list(dict.fromkeys(clip_ids))
        clips_by_id = {int(clip["id"]): clip for clip in store.list_clips()}
        if any(clip_id not in clips_by_id for clip_id in selected_ids):
            raise ValueError("所选剪藏不存在")

        clips = [clips_by_id[clip_id] for clip_id in selected_ids]
        folders = group_bookmarks_by_collection(clips, store)
        content, invalid_count = export_bookmark_folders_json(folders)
        folder_entry_count = sum(len(folder_clips) for _, folder_clips in folders)
        if invalid_count >= folder_entry_count:
            raise HTTPException(
                status_code=422,
                detail="所选剪藏中没有可导出的有效网页链接",
            )

        return Response(
            content=content,
            media_type="application/json; charset=utf-8",
            headers={
                "Content-Disposition": "attachment; filename=bookmarks-selected.json",
                "X-ClipNest-Invalid-URL-Count": str(invalid_count),
            },
        )

    @app.post("/api/clips/{clip_id}/snapshot")
    def create_clip_snapshot(
        clip_id: int,
        store: CollectionStore = Depends(get_store),
        snapshots: SnapshotStore = Depends(get_snapshot_store),
    ) -> dict:
        clip = store.get_clip(clip_id)
        if not clip.get("url"):
            raise ValueError("只有网页剪藏可以保存正文快照")
        return snapshots.save_snapshot(clip_id, str(clip["url"]))

    @app.patch("/api/clips/{clip_id}")
    def update_clip(
        clip_id: int,
        payload: ClipUpdate,
        store: CollectionStore = Depends(get_store),
    ) -> dict:
        return store.update_clip(
            clip_id,
            title=payload.title,
            tags=payload.tags,
            notes=payload.notes,
            content=payload.content,
            language=payload.language,
            collection_id=payload.collection_id,
        )

    @app.post("/api/clips/{clip_id}/complete")
    def complete_clip(
        clip_id: int, store: CollectionStore = Depends(get_store)
    ) -> dict:
        store.complete_clip(clip_id)
        clips = store.list_inbox()
        return {"count": len(clips), "next": clips[0] if clips else None}

    @app.get("/api/collections")
    def list_collections(
        store: CollectionStore = Depends(get_store)
    ) -> list[dict]:
        return store.list_collections()

    @app.post("/api/collections", status_code=201)
    def create_collection(
        payload: CollectionInput, store: CollectionStore = Depends(get_store)
    ) -> dict:
        return store.create_collection(payload.name)

    @app.patch("/api/collections/{collection_id}")
    def rename_collection(
        collection_id: int,
        payload: CollectionInput,
        store: CollectionStore = Depends(get_store),
    ) -> dict:
        return store.rename_collection(collection_id, payload.name)

    @app.delete("/api/collections/{collection_id}", status_code=204)
    def delete_collection(
        collection_id: int, store: CollectionStore = Depends(get_store)
    ) -> Response:
        store.delete_collection(collection_id)
        return Response(status_code=204)

    @app.put("/api/collections/{collection_id}/clips/order")
    def reorder_collection_clips(
        collection_id: int,
        payload: CollectionOrderInput,
        store: CollectionStore = Depends(get_store),
    ) -> dict:
        return store.reorder_collection_clips(collection_id, payload.clip_ids)

    @app.put("/api/collections/{collection_id}/clips/{clip_id}")
    def add_clip_to_collection(
        collection_id: int,
        clip_id: int,
        store: CollectionStore = Depends(get_store),
    ) -> dict:
        return store.add_clip(collection_id, clip_id)

    @app.delete("/api/collections/{collection_id}/clips/{clip_id}")
    def remove_clip_from_collection(
        collection_id: int,
        clip_id: int,
        store: CollectionStore = Depends(get_store),
    ) -> dict:
        return store.remove_clip(collection_id, clip_id)

    app.include_router(create_router(get_store, get_snapshot_store))
    app.include_router(create_shared_collections_router(get_store))
    app.include_router(create_epub_router(get_store, get_snapshot_store))
    app.mount(
        "/static",
        StaticFiles(directory=static_dir, check_dir=False),
        name="static",
    )
    # Bookmarklet submissions use POST /quick-capture; GET remains owned by
    # the standalone quick-capture page above.
    app.include_router(browser_capture_router)
    return app


app = create_app()
