# Clipnest

Clipnest 是一个本地优先的网页剪藏工具。保存网页链接后，可以按收藏集、标签和来源域名整理与筛选，并随时重新打开剪藏详情。

## 功能

- 保存网页链接、标题和标签，自动记录来源域名。
- 创建、重命名和删除收藏集，并把剪藏加入或移出收藏集。
- 首页显示最近收藏集及其中的条目数量。
- 按收藏集、标签和来源域名筛选剪藏，打开结果可查看详情并访问原网页。
- 使用 SQLite 在本机保存数据。

## 安装与运行

需要 Python 3.10 或更高版本。在仓库根目录执行：

```bash
export TMPDIR="${TMPDIR:-/tmp}"
python3 -m venv "$TMPDIR/venv"
. "$TMPDIR/venv/bin/activate"
python -m pip install -r requirements.txt
python -m uvicorn clipnest.app:app --app-dir src --host localhost --port 8000
```

依赖安装完成后，之后可直接运行最后一条 `uvicorn` 命令启动服务。

打开 <http://localhost:8000/> 使用网页界面。首次启动时，Clipnest 会在当前工作目录创建 `clipnest.sqlite3`。可通过 `CLIPNEST_DB_PATH` 指定数据库文件路径，例如：

```bash
CLIPNEST_DB_PATH=/path/to/clipnest.sqlite3 python -m uvicorn clipnest.app:app --app-dir src --host localhost --port 8000
```

## 使用方法

1. 在页面中添加网页链接，可填写标题并输入逗号分隔的标签。
2. 创建收藏集，在收藏集导航中选择一个收藏集，再将剪藏加入其中。
3. 使用收藏集、标签或来源域名筛选列表，选择条目查看详情。
4. 在收藏集导航中重命名或删除收藏集，也可以从当前收藏集中移除剪藏。

## HTTP API

运行服务后，可在 <http://localhost:8000/docs> 查看交互式 API 文档。主要接口如下：

- `GET /api/clips`：列出剪藏，可用 `collection`、`tag`、`source` 参数筛选。
- `POST /api/clips`：创建剪藏，请求内容包含 `url`，可选 `title` 和 `tags`。
- `GET /api/clips/{id}`：读取剪藏详情。
- `GET /api/collections`、`POST /api/collections`：列出或创建收藏集。
- `PATCH /api/collections/{id}`、`DELETE /api/collections/{id}`：重命名或删除收藏集。
- `PUT /api/collections/{id}/clips/{clip_id}`、`DELETE /api/collections/{id}/clips/{clip_id}`：加入或移出剪藏。
