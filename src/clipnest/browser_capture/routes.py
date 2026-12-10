"""Pages opened by the ClipNest browser bookmarklet."""

import json
from pathlib import Path
from urllib.parse import parse_qs

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, Response


router = APIRouter()


@router.post("/quick-capture", include_in_schema=False)
async def prepare_quick_capture(request: Request) -> Response:
    """Prefill the capture page without placing selected text in its URL."""
    form = parse_qs((await request.body()).decode("utf-8"), keep_blank_values=True)
    capture_data = {
        name: form.get(name, [""])[0]
        for name in ("url", "title", "content")
    }
    index_file = Path(__file__).parents[1] / "static" / "index.html"
    if not index_file.is_file():
        return HTMLResponse("ClipNest 界面尚未安装", status_code=404)

    html = index_file.read_text(encoding="utf-8")
    embedded_data = json.dumps(capture_data, ensure_ascii=False)
    embedded_data = (
        embedded_data.replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )
    html = html.replace(
        '<script id="quickCaptureData" type="application/json">{}</script>',
        f'<script id="quickCaptureData" type="application/json">{embedded_data}</script>',
        1,
    )
    return HTMLResponse(html, headers={"Cache-Control": "no-store"})
