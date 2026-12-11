"""FastAPI application for managing saved links and collections."""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import Depends, FastAPI, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from clipnest.browser_capture.routes import router as browser_capture_router
from clipnest.collections import CollectionStore
from clipnest.epub_export.router import create_router as create_epub_router
from clipnest.offline_snapshots import SnapshotStore
from clipnest.quick_capture import create_router
from clipnest.shared_collections.router import (
    create_router as create_shared_collections_router,
)


class ClipInput(BaseModel):
    url: str | None = None
    title: str | None = None
    tags: list[str] = Field(default_factory=list)
    content: str | None = None
    source_type: str = "web"
    send_to_inbox: bool = False
    notes: str = ""
    collection_id: int | None = None


class ClipUpdate(BaseModel):
    title: str
    tags: list[str] = Field(default_factory=list)
    notes: str = ""
    collection_id: int | None = None


class CollectionInput(BaseModel):
    name: str


class HighlightInput(BaseModel):
    text: str
    annotation: str = ""
    start_offset: int | None = None
    end_offset: int | None = None
    prefix: str = ""
    suffix: str = ""


def create_app(database_path: str | os.PathLike[str] | None = None) -> FastAPI:
    """Build an app without opening the SQLite database until its first request."""
    app = FastAPI(title="ClipNest", description="本地剪藏与收藏集管理")
    static_dir = Path(__file__).parent / "static"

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

    @app.get("/api/clips")
    def list_clips(
        store: CollectionStore = Depends(get_store),
        collection: int | None = None,
        tag: str | None = None,
        source: str | None = None,
        q: str | None = None,
    ) -> list[dict]:
        return store.list_clips(
            collection_id=collection, tag=tag, source=source, query=q
        )

    @app.get("/api/inbox")
    def list_inbox(store: CollectionStore = Depends(get_store)) -> dict:
        clips = store.list_inbox()
        return {"count": len(clips), "clips": clips}

    @app.post("/api/clips", status_code=201)
    def create_clip(
        payload: ClipInput, store: CollectionStore = Depends(get_store)
    ) -> dict:
        return store.create_clip(
            url=payload.url,
            title=payload.title,
            tags=payload.tags,
            content=payload.content,
            source_type=payload.source_type,
            send_to_inbox=payload.send_to_inbox,
            notes=payload.notes,
            collection_id=payload.collection_id,
        )

    @app.get("/api/clips/{clip_id}")
    def get_clip(
        clip_id: int, store: CollectionStore = Depends(get_store)
    ) -> dict:
        return store.get_clip(clip_id)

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
