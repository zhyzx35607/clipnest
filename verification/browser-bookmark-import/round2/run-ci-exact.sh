#!/usr/bin/env bash
set -euo pipefail

python -m pip install -r requirements.txt Pillow httpx pytest ruff
python -m playwright install --with-deps chromium
sudo apt-get install --yes --no-install-recommends \
  tesseract-ocr tesseract-ocr-chi-sim tesseract-ocr-eng fonts-noto-cjk
python -m compileall -q src scripts
python -m pytest -q
ruff check .
if git grep -nEI 'BEGIN (RSA|OPENSSH|EC|DSA) PRIVATE KEY|gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}|sk-[A-Za-z0-9]{20,}' -- .; then
  echo "发现疑似密钥，请先移除或脱敏。" >&2
  exit 1
fi
python scripts/smoke_clipnest_bookmark_json_export.py
python scripts/smoke_clipnest_bookmark_html_export.py
python scripts/smoke_clipnest_bookmark_json_restore.py
python scripts/smoke_clipnest_bookmark_import.py
python scripts/smoke_filtered_bookmark_export.py
python scripts/smoke_clipnest_bookmark_collections.py
python scripts/smoke_clipnest_link_health.py
echo "CI_GREEN head_sha=$(git rev-parse HEAD)"
