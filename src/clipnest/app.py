"""FastAPI application for managing saved links and collections."""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import Depends, FastAPI, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from clipnest.collections import CollectionStore


class ClipInput(BaseModel):
    url: str
    title: str | None = None
    tags: list[str] = Field(default_factory=list)


class CollectionInput(BaseModel):
    name: str


def create_app(database_path: str | os.PathLike[str] | None = None) -> FastAPI:
    """Build an app without opening the SQLite database until its first request."""
    app = FastAPI(title="Clipnest", description="本地剪藏与收藏集管理")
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

    @app.exception_handler(ValueError)
    async def invalid_input_handler(_: Request, exc: ValueError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=422)

    @app.exception_handler(LookupError)
    async def missing_item_handler(_: Request, exc: LookupError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=404)

    @app.get("/", include_in_schema=False)
    def home() -> Response:
        index_file = static_dir / "index.html"
        if index_file.is_file():
            return FileResponse(index_file, media_type="text/html")
        return HTMLResponse("Clipnest 界面尚未安装", status_code=404)

    @app.get("/api/clips")
    def list_clips(
        store: CollectionStore = Depends(get_store),
        collection: int | None = None,
        tag: str | None = None,
        source: str | None = None,
    ) -> list[dict]:
        return store.list_clips(collection_id=collection, tag=tag, source=source)

    @app.post("/api/clips", status_code=201)
    def create_clip(
        payload: ClipInput, store: CollectionStore = Depends(get_store)
    ) -> dict:
        return store.create_clip(payload.url, payload.title, payload.tags)

    @app.get("/api/clips/{clip_id}")
    def get_clip(
        clip_id: int, store: CollectionStore = Depends(get_store)
    ) -> dict:
        return store.get_clip(clip_id)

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

    app.mount(
        "/static",
        StaticFiles(directory=static_dir, check_dir=False),
        name="static",
    )
    return app


app = create_app()
