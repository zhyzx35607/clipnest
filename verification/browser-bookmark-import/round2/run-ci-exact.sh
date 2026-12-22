#!/usr/bin/env bash
set -euo pipefail

export DEBIAN_FRONTEND=noninteractive
for attempt in 1 2 3; do
  if timeout 45s sudo apt-get update \
    -o Acquire::Retries=3 \
    -o Acquire::http::Timeout=15 \
    -o Acquire::https::Timeout=15; then
    break
  fi
  if [ "$attempt" -eq 3 ]; then
    echo "apt-get update 在 3 次有界尝试后仍失败" >&2
    exit 1
  fi
  sleep 5
done
for attempt in 1 2 3; do
  if timeout 45s sudo apt-get install --yes --no-install-recommends \
    tesseract-ocr tesseract-ocr-chi-sim tesseract-ocr-eng fonts-noto-cjk xvfb; then
    break
  fi
  if [ "$attempt" -eq 3 ]; then
    echo "apt-get install 在 3 次有界尝试后仍失败" >&2
    exit 1
  fi
  sleep 5
done

python -m pip install -r requirements.txt Pillow httpx pytest ruff
python -m playwright install --with-deps chromium
python -m compileall -q src scripts
python -m pytest -q
ruff check .
python scripts/smoke_code_snippet_preview.py
python scripts/smoke_snippet_tag_search.py
python scripts/smoke_snippet_content_search.py
python scripts/smoke_snippet_quick_search.py
python scripts/smoke_snippet_batch_copy.py
python scripts/smoke_snippet_library_transfer.py
python scripts/smoke_snippet_collections.py
python scripts/smoke_collection_markdown_export.py
python scripts/smoke_clip_collection_export.py
python scripts/smoke_clipnest_markdown_export.py
python scripts/smoke_clip_markdown_export.py
python scripts/smoke_clipnest_bookmark_ci_recovery.py
python scripts/smoke_browser_bookmark_import.py
python scripts/smoke_filtered_bookmark_export.py
python scripts/smoke_clip_domain_filter.py
python scripts/smoke_clip_content_search.py
python scripts/smoke_search_hit_navigation.py
python scripts/smoke_clipnest_filtered_reading.py
python scripts/smoke_clipnest_detail_keyword_navigation.py --artifacts-dir /tmp/clipnest-detail-keyword-navigation
python scripts/smoke_clipnest_quote_copy.py --launch
python scripts/smoke_saved_search_views.py
python scripts/smoke_snippet_version_history.py
python scripts/smoke_similar_snippets.py
python scripts/smoke_snippet_variables.py
echo "CI_GREEN head_sha=$(git rev-parse HEAD)"
