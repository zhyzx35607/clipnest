"""Routes and metadata extraction for the quick-capture page."""

from __future__ import annotations

from collections.abc import Callable
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import Request as URLRequest, urlopen

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from clipnest.collections import CollectionStore
from clipnest.duplicate_warning import find_similar_clips
from clipnest.offline_snapshots import SnapshotStore


class PreviewInput(BaseModel):
    url: str


class SaveInput(BaseModel):
    url: str | None = None
    text: str | None = None
    title: str | None = None
    description: str | None = None
    notes: str = ""
    save_snapshot: bool = False
    confirmed: bool = False


class _TitleParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._inside_title = False
        self._title_parts: list[str] = []
        self.og_title = ""
        self.description = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "title":
            self._inside_title = True
        if tag == "meta":
            values = dict(attrs)
            if (values.get("property") or "").casefold() == "og:title":
                self.og_title = values.get("content") or self.og_title
            if (values.get("name") or "").casefold() == "description":
                self.description = values.get("content") or self.description
            if (values.get("property") or "").casefold() == "og:description":
                self.description = values.get("content") or self.description

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._inside_title = False

    def handle_data(self, data: str) -> None:
        if self._inside_title:
            self._title_parts.append(data)

    def title(self) -> str:
        return " ".join(self.og_title.split()) or " ".join(
            " ".join(self._title_parts).split()
        )


def _normalize_capture_url(value: str) -> str:
    candidate = value.strip()
    if not candidate:
        raise ValueError("请粘贴网页链接")
    parsed = urlsplit(candidate)
    if not parsed.scheme:
        candidate = f"https://{candidate}"
        parsed = urlsplit(candidate)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise ValueError("请输入有效的 http 或 https 网页链接")
    return candidate


def preview_url(url: str) -> dict[str, object]:
    normalized_url = _normalize_capture_url(url)
    parsed_url = urlsplit(normalized_url)
    source_domain = parsed_url.hostname or ""
    fallback_title = source_domain or normalized_url
    page_title = ""
    description = ""
    try:
        request = URLRequest(
            normalized_url,
            headers={"User-Agent": "Clipnest/1.0", "Accept": "text/html,*/*;q=0.8"},
        )
        with urlopen(request, timeout=4) as response:
            content_type = response.headers.get_content_type()
            body = response.read(1_000_000)
            if content_type == "text/html":
                charset = response.headers.get_content_charset() or "utf-8"
                parser = _TitleParser()
                parser.feed(body.decode(charset, errors="replace"))
                page_title = parser.title()[:300]
                description = " ".join(parser.description.split())[:2000]
    except (OSError, URLError, UnicodeError, LookupError, ValueError):
        pass

    return {
        "url": normalized_url,
        "title": page_title or fallback_title,
        "source_domain": source_domain,
        "description": description,
        "fetched": bool(page_title),
    }


def _text_title(text: str) -> str:
    first_line = next((line.strip() for line in text.splitlines() if line.strip()), "")
    return first_line[:120] or "文字剪藏"


def create_router(
    get_store: Callable[..., CollectionStore],
    get_snapshot_store: Callable[..., SnapshotStore],
) -> APIRouter:
    """Create quick-capture routes using the app's existing SQLite store dependency."""
    router = APIRouter()
    page = Path(__file__).with_name("index.html")

    @router.get("/quick-capture", include_in_schema=False)
    def quick_capture_page() -> FileResponse:
        return FileResponse(page, media_type="text/html")

    @router.post("/api/quick-capture/preview")
    def quick_capture_preview(payload: PreviewInput) -> dict[str, object]:
        return preview_url(payload.url)

    @router.post("/api/quick-capture", status_code=201)
    def save_quick_capture(
        payload: SaveInput,
        store: CollectionStore = Depends(get_store),
        snapshots: SnapshotStore = Depends(get_snapshot_store),
    ) -> dict[str, object]:
        url = (payload.url or "").strip()
        text = (payload.text or "").strip()
        notes = payload.notes.strip()
        title = (payload.title or "").strip()
        if bool(url) == bool(text):
            raise ValueError("请粘贴一个网页链接或一段文字")

        if url:
            normalized_url = _normalize_capture_url(url)
            metadata = None
            if not title or payload.description is None:
                metadata = preview_url(normalized_url)
            if not title:
                title = str(metadata["title"])
            description = (
                payload.description
                if payload.description is not None
                else str(metadata["description"])
            )
            clip_data = {
                "url": normalized_url,
                "title": title,
                "content": description,
                "notes": notes,
            }
            source_type = "web"
        else:
            title = title or _text_title(text)
            clip_data = {
                "url": "",
                "title": title,
                "content": text,
                "notes": notes,
            }
            source_type = "text"

        if not payload.confirmed:
            similar_clips = find_similar_clips(clip_data, store.list_clips())
            if similar_clips:
                raise HTTPException(
                    status_code=409,
                    detail={
                        "code": "similar_clips",
                        "message": "发现可能相似的已有剪藏，请核对后确认是否继续保存。",
                        "clips": similar_clips,
                    },
                )

        if url:
            clip = store.create_clip(
                url=normalized_url,
                title=title,
                content=description,
                source_type="web",
                send_to_inbox=True,
                notes=notes,
            )
        else:
            clip = store.create_clip(
                title=title,
                content=text,
                source_type=source_type,
                send_to_inbox=True,
                notes=notes,
            )
        result: dict[str, object] = {"clip": clip, "redirect": "/inbox"}
        if payload.save_snapshot and url:
            try:
                result["snapshot"] = snapshots.save_snapshot(
                    int(clip["id"]), str(clip["url"])
                )
            except ValueError as exc:
                result["snapshot_error"] = str(exc)
        return result

    return router
