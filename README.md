# Clipnest

Clipnest 是一个本地优先的剪藏与整理工具。把网页链接或文字保存下来，先放进收件箱，再逐条补充信息并归入收藏集。

## 功能

- 保存网页链接和文字内容，可选择是否送入收件箱。
- 首页显示待整理数量，并提供收件箱快捷入口。
- 在收件箱连续整理内容，补充标题、标签和备注，选择收藏集后完成并自动打开下一条。
- 按标题、链接或内容搜索剪藏，也可在收藏集中浏览归档内容。
- 使用 SQLite 在本机保存剪藏和整理状态。

## 安装与运行

需要 Python 3.11 或更高版本。在项目根目录运行：

```sh
python3 -m venv "${TMPDIR:-/tmp}/venv"
"${TMPDIR:-/tmp}/venv/bin/python" -m pip install -r requirements.txt
PYTHONPATH=src "${TMPDIR:-/tmp}/venv/bin/python" -m uvicorn clipnest.app:app --reload
```

打开 <http://127.0.0.1:8000> 使用网页界面。服务默认把 SQLite 数据库存放在启动目录中的 `clipnest.sqlite3`。可通过 `CLIPNEST_DB_PATH` 指定其他数据库文件路径。

## 使用收件箱

1. 在首页填写网页链接或文字内容，勾选“保存到收件箱，稍后整理”后保存。取消勾选时，剪藏会直接保存在剪藏列表中。
2. 点击首页的待整理数量或导航栏中的“收件箱”，开始处理队列中的第一条内容。
3. 补充标题、标签和备注，并选择要归入的收藏集。
4. 点击“完成并整理下一条”保存修改并继续处理。收件箱清空后，可从首页继续保存新内容。

收藏集可从导航栏打开和管理。首页搜索框支持查找标题、链接和剪藏内容。

## 开发检查

```sh
python -m compileall -q src scripts
python scripts/smoke.py
```
