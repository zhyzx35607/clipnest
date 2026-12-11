"""Management and reader routes for shareable themed reading pages."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse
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
    ) -> None:
        store.delete_shared_collection(page_id)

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
                        for key in ("title", "content", "url", "source_type")
                    },
                    "highlights": [
                        {"id": item["id"], "text": item["text"]}
                        for item in store.list_highlights(clip["id"])
                    ],
                }
                for clip in page["clips"]
            ],
        }

    return router
