# 浏览器书签导入示例

[`bookmarks.html`](./bookmarks.html) 是一个脱敏的 Netscape Bookmark HTML 示例文件。文件包含嵌套文件夹、中文标题、一个已有收藏示例和一个重复网址，可用于验证预览、重复处理和文件夹归类。

## 支持的文件格式

Chrome 和 Firefox 的书签管理器都能导出 Netscape Bookmark HTML，导出的文件通常使用 `.html` 或 `.htm` 扩展名。其他能够生成 Netscape Bookmark HTML 的工具也可以使用，只要书签使用 `<A HREF="...">` 元素，文件夹使用可选的 `<H3>` 元素。

ClipNest 只读取文件中的标题、网址、备注和文件夹路径。导入过程不会连接 Chrome 或 Firefox 账号，不会打开书签网址，也不会抓取网页正文。网址必须是格式有效且不含账号密码的 `http` 或 `https` 地址。

## 从网页导入

1. 在 Chrome、Firefox 或其他浏览器的书签管理器中选择“导出书签”，保存生成的 `.html` 或 `.htm` 文件。
2. 启动 ClipNest，打开“设置”页的“导入浏览器书签”区域，选择导出的文件。
3. 选择文件夹模式。HTML 导入在两种模式下都会把完整文件夹路径写成一个标签，例如 `工程 / 部署`。“收藏集”模式还会按完整路径创建或复用同名收藏集。JSON 备份在“标签”模式下会追加完整文件夹路径标签，在“收藏集”模式下会保留备份标签并将文件夹路径用于收藏集。
4. 选择重复模式。“跳过”会跳过收藏库中已有的网址和本次文件中先前出现的相同网址。“更新”会保留已有剪藏的 ID 和正文，并使用导入条目的标题、备注和标签更新它。HTML 收藏集模式会把完整文件夹路径对应的收藏集加入更新后的剪藏，已有收藏集归属会保留。
5. 点击“预览书签”检查条目和统计，确认后点击“确认导入”。预览不会写入收藏库。导入完成后，可点击“查看剪藏列表”返回剪藏列表。

重复项按网址字符串完全相同判断，既包括收藏库已有网址，也包括本次文件中前面已经出现的网址。无效网址包括非 `http` 或 `https`、缺少主机名、含账号密码以及格式错误的地址。预览的 `total_count`、`valid_count`、`invalid_count`、`duplicate_count` 和 `importable_count` 分别表示总条目数、有效条目数、无效条目数、重复条目数和按当前重复模式可处理的条目数。确认结果的 `imported_count`、`updated_count`、`skipped_count` 和 `invalid_count` 分别表示新建、更新、跳过和无效数量。无效条目会同时计入 `skipped_count`。

## 通过 API 导入 HTML

从项目根目录运行以下命令。ClipNest 服务默认监听 `http://127.0.0.1:8000`。先用 Python 把示例 HTML 放进 JSON 请求体，命令会在项目根目录生成请求文件：

```sh
python - <<'PY' > bookmark-import-html-request.json
import json
from pathlib import Path

print(json.dumps({
    "html": Path("examples/bookmark_import/bookmarks.html").read_text(encoding="utf-8"),
    "folder_mode": "tags",
    "duplicate_mode": "skip",
}, ensure_ascii=False))
PY

curl -sS -X POST http://127.0.0.1:8000/api/bookmark-import/preview \
  -H 'Content-Type: application/json' \
  --data-binary @bookmark-import-html-request.json
```

检查预览响应后，再运行确认命令：

```sh
curl -sS -X POST http://127.0.0.1:8000/api/bookmark-import/confirm \
  -H 'Content-Type: application/json' \
  --data-binary @bookmark-import-html-request.json
```

请求体中的 `html` 可替换为其他 Netscape Bookmark HTML 的完整文本。`folder_mode` 可设为 `tags` 或 `collections`，`duplicate_mode` 可设为 `skip` 或 `update`。`html` 和 `json_backup` 不能同时提供。两个接口使用同一个请求体，确认前应先检查预览响应。

## 通过 API 恢复 JSON 书签

书签 JSON 请求的格式如下。顶层使用 `json_backup`，其中的 `folders` 数组包含文件夹名称和书签，书签可以带 `tags` 和 `notes`：

```json
{
  "json_backup": {
    "folders": [
      {
        "name": "阅读",
        "bookmarks": [
          {
            "title": "示例文档",
            "url": "https://example.test/guide",
            "tags": ["参考"],
            "notes": "稍后阅读"
          }
        ]
      }
    ]
  },
  "folder_mode": "tags",
  "duplicate_mode": "skip"
}
```

从项目根目录将请求保存为 `bookmark-import-json-request.json` 后，先调用预览接口：

```sh
curl -sS -X POST http://127.0.0.1:8000/api/bookmark-import/preview \
  -H 'Content-Type: application/json' \
  --data-binary @bookmark-import-json-request.json
```

检查预览响应后，再调用确认接口：

```sh
curl -sS -X POST http://127.0.0.1:8000/api/bookmark-import/confirm \
  -H 'Content-Type: application/json' \
  --data-binary @bookmark-import-json-request.json
```

JSON 恢复会保留备份中的标题、网址、标签和备注。使用 `folder_mode=tags` 时会追加文件夹名标签，使用 `folder_mode=collections` 时会把文件夹名用于收藏集并保留备份标签。

## 烟测命令

从项目根目录安装 `requirements.txt` 中的依赖和 Playwright Chromium 后，可运行以下命令。脚本会自行启动服务并使用临时数据库：

```sh
python scripts/smoke_clipnest_bookmark_import.py
python scripts/smoke_clipnest_bookmark_json_restore.py
```
