"""Management and reader routes for shareable themed reading pages."""

from __future__ import annotations

import base64
import html
from pathlib import Path
from typing import Callable
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from clipnest.collections import CollectionStore


class SharedCollectionInput(BaseModel):
    title: str
    description: str = ""
    collection_id: int
    clip_ids: list[int] = Field(default_factory=list)


def create_router(get_store: Callable[..., CollectionStore]) -> APIRouter:
    router = APIRouter()
    static_dir = Path(__file__).parent

    @router.get("/topics", include_in_schema=False)
    def topics_page() -> FileResponse:
        return FileResponse(static_dir / "manage.html", media_type="text/html")

    @router.get("/read/{share_id}", include_in_schema=False)
    def shared_reader_page(
        share_id: str, store: CollectionStore = Depends(get_store)
    ) -> FileResponse:
        store.get_shared_collection_by_share_id(share_id)
        return FileResponse(static_dir / "reader.html", media_type="text/html")

    @router.get("/api/shared-collections")
    def list_shared_collections(
        collection_id: int | None = None,
        store: CollectionStore = Depends(get_store),
    ) -> list[dict]:
        return store.list_shared_collections(collection_id)

    @router.post("/api/shared-collections", status_code=201)
    def create_shared_collection(
        payload: SharedCollectionInput,
        store: CollectionStore = Depends(get_store),
    ) -> dict:
        return store.create_shared_collection(
            title=payload.title,
            description=payload.description,
            collection_id=payload.collection_id,
            clip_ids=payload.clip_ids,
        )

    @router.get("/api/shared-collections/{page_id}")
    def get_shared_collection(
        page_id: int, store: CollectionStore = Depends(get_store)
    ) -> dict:
        return store.get_shared_collection(page_id)

    @router.put("/api/shared-collections/{page_id}")
    def update_shared_collection(
        page_id: int,
        payload: SharedCollectionInput,
        store: CollectionStore = Depends(get_store),
    ) -> dict:
        return store.update_shared_collection(
            page_id,
            title=payload.title,
            description=payload.description,
            collection_id=payload.collection_id,
            clip_ids=payload.clip_ids,
        )

    @router.delete("/api/shared-collections/{page_id}", status_code=204)
    def delete_shared_collection(
        page_id: int, store: CollectionStore = Depends(get_store)
    ) -> Response:
        store.delete_shared_collection(page_id)
        return Response(status_code=204)

    @router.get("/api/shared/{share_id}")
    def get_shared_collection_for_reader(
        share_id: str, store: CollectionStore = Depends(get_store)
    ) -> dict:
        page = store.get_shared_collection_by_share_id(share_id)
        return {
            "title": page["title"],
            "description": page["description"],
            "clips": [
                {
                    "id": clip["id"],
                    **{
                        key: clip[key]
                        for key in (
                            "title",
                            "content",
                            "notes",
                            "url",
                            "source_type",
                            "corrected_ocr_text",
                            "raw_ocr_text",
                        )
                    },
                    "image_url": (
                        f"/api/clips/{clip['id']}/image"
                        if clip["source_type"] == "image"
                        else None
                    ),
                    "highlights": [
                        {"id": item["id"], "text": item["text"]}
                        for item in store.list_highlights(clip["id"])
                    ],
                }
                for clip in page["clips"]
            ],
        }

    @router.get("/api/shared/{share_id}/html")
    def export_shared_collection_html(
        share_id: str, store: CollectionStore = Depends(get_store)
    ) -> Response:
        page = store.get_shared_collection_by_share_id(share_id)
        content = _render_export_html(page, store)
        filename = quote((str(page["title"]).strip() or "主题阅读清单") + ".html", safe="")
        return Response(
            content=content,
            media_type="text/html; charset=utf-8",
            headers={
                "Content-Disposition": (
                    'attachment; filename="clipnest-collection.html"; '
                    f"filename*=UTF-8''{filename}"
                )
            },
        )

    return router


def _render_export_html(page: dict, store: CollectionStore) -> str:
    title = html.escape(str(page["title"]), quote=True)
    description = html.escape(str(page["description"]), quote=True)
    articles = []
    for index, clip in enumerate(page["clips"], start=1):
        clip_title = html.escape(str(clip["title"] or clip["url"] or "未命名剪藏"), quote=True)
        sections = [
            f'<span class="number">{index}</span>',
            f"<h2>{clip_title}</h2>",
        ]
        notes = str(clip["notes"] or "").strip()
        if notes:
            sections.append(f'<p class="notes">{html.escape(notes)}</p>')

        body = str(clip["content"] or "").strip()
        if clip["source_type"] == "image":
            image = store.get_clip_image(clip["id"])
            image_data = base64.b64encode(image["image_data"]).decode("ascii")
            image_src = f"data:{image['mime_type']};base64,{image_data}"
            sections.append(
                f'<img class="clip-image" src="{html.escape(image_src, quote=True)}" '
                f'alt="{clip_title}">'
            )
            body = str(clip["corrected_ocr_text"] or clip["raw_ocr_text"] or body).strip()
        if body:
            sections.append(f'<p class="content">{html.escape(body)}</p>')

        highlights = store.list_highlights(clip["id"])
        if highlights:
            quoted_highlights = "".join(
                f"<li>{html.escape(str(item['text']))}</li>" for item in highlights
            )
            sections.append(f'<section class="highlights"><h3>摘录</h3><ul>{quoted_highlights}</ul></section>')

        url = str(clip["url"] or "").strip()
        parsed_url = urlsplit(url)
        if parsed_url.scheme in {"http", "https"} and parsed_url.netloc:
            safe_url = html.escape(url, quote=True)
            sections.append(
                f'<a class="original" href="{safe_url}" target="_blank" '
                'rel="noopener noreferrer">阅读原文 ↗</a>'
            )
        articles.append(f'<article>{"".join(sections)}</article>')

    summary = f'<p class="description">{description}</p>' if description else ""
    return f'''<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{title} · ClipNest</title>
  <style>
    :root {{ color-scheme:light; --ink:#22302d; --muted:#65716d; --line:#dfe4dc; --paper:#fff; --canvas:#f5f4ef; --green:#286b52; --soft:#e7f1e9; font:17px/1.7 Georgia,"Noto Serif SC",serif; }}
    * {{ box-sizing:border-box; }} body {{ margin:0; color:var(--ink); background:var(--canvas); }}
    main {{ width:min(760px,calc(100% - 36px)); margin:0 auto; padding:56px 0 80px; }}
    .eyebrow {{ margin:0 0 14px; color:var(--green); font:700 12px/1.4 system-ui,sans-serif; letter-spacing:.14em; }}
    h1 {{ margin:0; font-size:clamp(34px,7vw,55px); line-height:1.2; }} .description {{ margin:20px 0 0; color:var(--muted); white-space:pre-wrap; }}
    .count {{ margin:28px 0 16px; color:var(--muted); font:14px/1.5 system-ui,sans-serif; }}
    .reading-list {{ display:grid; gap:14px; }} article {{ position:relative; padding:25px 28px 25px 72px; border:1px solid var(--line); border-radius:12px; background:var(--paper); }}
    .number {{ position:absolute; top:26px; left:24px; display:grid; place-items:center; width:30px; height:30px; border-radius:50%; color:#194d3a; background:var(--soft); font:700 13px/1 system-ui,sans-serif; }}
    h2 {{ margin:0 0 12px; font-size:23px; line-height:1.4; }} p {{ white-space:pre-wrap; overflow-wrap:anywhere; }} .notes {{ color:var(--muted); }}
    .clip-image {{ display:block; max-width:100%; max-height:680px; margin:16px 0; object-fit:contain; }} .highlights {{ margin-top:18px; padding:14px 18px; border-radius:9px; background:#f6f8f3; }}
    .highlights h3 {{ margin:0 0 8px; font:650 13px/1.5 system-ui,sans-serif; }} .highlights ul {{ margin:0; padding-left:20px; }} .original {{ display:inline-block; margin-top:10px; color:#194d3a; font:650 14px/1.5 system-ui,sans-serif; }}
    footer {{ margin-top:38px; color:var(--muted); text-align:center; font:13px/1.5 system-ui,sans-serif; }}
    @media(max-width:520px) {{ main {{ padding:42px 0 55px; }} article {{ padding:22px 18px 22px 59px; }} .number {{ top:23px; left:17px; }} h2 {{ font-size:20px; }} }}
    @media print {{ body {{ background:#fff; }} main {{ width:auto; padding:0; }} article {{ break-inside:avoid; box-shadow:none; }} }}
  </style>
</head>
<body><main>
  <p class="eyebrow">ClipNest · 主题阅读</p>
  <h1>{title}</h1>
  {summary}
  <p class="count">{len(page['clips'])} 条剪藏 · 按主题编排顺序排列</p>
  <section class="reading-list">{''.join(articles)}</section>
  <footer>由 ClipNest 生成的独立阅读清单</footer>
</main></body>
</html>'''
