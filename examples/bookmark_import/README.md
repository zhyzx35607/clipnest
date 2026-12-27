# 浏览器书签导入示例

[`bookmarks.html`](./bookmarks.html) 是一个脱敏的 Netscape Bookmark HTML 示例文件。文件包含嵌套文件夹、中文标题、一个建议预先保存到收藏库的网址、一个文件内重复网址和一个无效网址，可用于验证预览、重复处理和文件夹归类。示例中的“已有收藏”网址不会自动出现在收藏库中；要预览为库内已有，需先自行保存该网址。带四条新增网址的设置页预览示例见 [`bookmark_import_preview`](../bookmark_import_preview/README.md)。

## 支持的文件格式

Chrome 和 Firefox 的书签管理器都能导出 Netscape Bookmark HTML，导出的文件通常使用 `.html` 或 `.htm` 扩展名。其他能够生成 Netscape Bookmark HTML 的工具也可以使用，只要书签使用 `<A HREF="...">` 元素，文件夹使用可选的 `<H3>` 元素。

ClipNest 只读取文件中的标题、网址、备注和文件夹路径。导入过程不会连接 Chrome 或 Firefox 账号，不会打开书签网址，也不会抓取网页正文。网址必须是格式有效且不含账号密码的 `http` 或 `https` 地址。

## 从网页导入

1. 在 Chrome、Firefox 或其他浏览器的书签管理器中选择“导出书签”，保存生成的 `.html` 或 `.htm` 文件。
2. 启动 ClipNest，打开“设置”页的“导入浏览器书签”区域，选择导出的文件。
3. 选择文件夹模式。HTML 新增条目在两种模式下都会把完整文件夹路径写成一个标签，例如 `工程 / 部署`。“收藏集”模式还会按完整路径创建或复用同名收藏集；跳过的重复项不会创建或更改收藏集。
4. HTML 导入只支持跳过重复项：收藏库中已有的完全相同网址和本次文件中重复出现的网址都会跳过，已有剪藏的内容、标签及收藏集归属不会被 HTML 改写。JSON 书签备份另支持“跳过”或“更新”；更新规则见下文 JSON 恢复章节。
5. 点击“预览书签”检查新增、库内已有、文件内重复三类数量及条目明细。可展开明细查看完整网址和目标收藏集；库内已有项可点“打开已有收藏”核对。预览不会写入收藏库，也不会创建目标收藏集。确认后点击“确认导入”；取消预览同样不写入任何数据。导入完成后，可点击“查看剪藏列表”返回剪藏列表。

重复项按网址字符串完全相同判断，既不去掉查询参数或 `#` 片段，也不合并 `http` 和 `https`。无效网址包括非 `http` 或 `https`、缺少主机名、含账号密码以及格式错误的地址。HTML 预览中的 `new_count`、`existing_count`、`file_duplicate_count` 分别表示新增、收藏库已有和文件内重复的网址数；`duplicate_count` 是后两者之和，`importable_count` 等于 `new_count`。`total_count`、`valid_count` 和 `invalid_count` 表示总条目、有效条目和无效条目数。确认结果的 `imported_count`、`updated_count`、`skipped_count` 和 `invalid_count` 分别表示新建、更新、跳过和无效数量；HTML 不更新，故 `updated_count` 为 0。无效条目会同时计入 `skipped_count`。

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

请求体中的 `html` 可替换为其他 Netscape Bookmark HTML 的完整文本。`folder_mode` 可设为 `tags` 或 `collections`。HTML 请求必须使用 `duplicate_mode=skip`（省略时也默认为 `skip`）；使用 `update` 调用预览或确认接口会返回 HTTP 422，不会导入或更新收藏。`html` 和 `json_backup` 不能同时提供。两个接口使用同一个请求体，确认前应先检查预览响应。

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

JSON 恢复会保留备份中的标题、网址、标签和备注。使用 `folder_mode=tags` 时会追加文件夹名标签，使用 `folder_mode=collections` 时会把文件夹名用于收藏集并保留备份标签。`duplicate_mode=skip` 会跳过收藏库中已有的网址及文件内重复网址；`duplicate_mode=update` 则会更新已有网址对应剪藏的标题、备注、标签和收藏集处理结果，保留其 ID 与正文。HTML 不支持这项更新行为。

## 烟测命令

按根目录说明安装依赖并激活虚拟环境，准备好 Playwright Chromium 后，可从项目根目录运行以下命令。脚本会自行启动服务并使用临时数据库：

```sh
python scripts/smoke_clipnest_bookmark_import.py
python scripts/smoke_clipnest_bookmark_json_restore.py
python scripts/smoke_clipnest_import_preview.py
```
