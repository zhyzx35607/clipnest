"""简体中文命令行入口。"""

from __future__ import annotations

import argparse
import os

import uvicorn


class ChineseHelpFormatter(argparse.HelpFormatter):
    def _format_usage(self, usage, actions, groups, prefix):
        if prefix is None:
            prefix = "用法："
        return super()._format_usage(usage, actions, groups, prefix)


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="python -m clipnest",
        description="启动 ClipNest 本地剪藏与模板管理服务，或按标签查找剪藏。",
        add_help=False,
        formatter_class=ChineseHelpFormatter,
    )
    options = parser.add_argument_group("选项")
    options.add_argument("-h", "--help", action="help", help="显示此帮助信息并退出")
    options.add_argument("--host", metavar="地址", default="127.0.0.1", help="监听地址（默认：127.0.0.1）")
    options.add_argument("--port", metavar="端口", type=int, default=8000, help="监听端口（默认：8000）")
    options.add_argument("--reload", action="store_true", help="开发时监视文件变化并自动重启")
    options.add_argument("--db-path", metavar="数据库文件路径", help="SQLite 数据库文件路径；也可使用 CLIPNEST_DB_PATH")

    commands = parser.add_subparsers(dest="command", title="命令", metavar="子命令")
    search_parser = commands.add_parser(
        "search-tag",
        help="按精确标签查找剪藏",
        description="按标签查找剪藏，并显示可在网页界面打开的入口。",
        add_help=False,
        formatter_class=ChineseHelpFormatter,
    )
    search_options = search_parser.add_argument_group("选项")
    search_arguments = search_parser.add_argument_group("参数")
    search_options.add_argument("-h", "--help", action="help", help="显示此帮助信息并退出")
    search_arguments.add_argument("标签", metavar="标签", help="要精确匹配的标签")
    search_options.add_argument(
        "--db-path",
        metavar="数据库文件路径",
        default=argparse.SUPPRESS,
        help="SQLite 数据库文件路径；也可使用 CLIPNEST_DB_PATH",
    )

    args = parser.parse_args()

    if args.command == "search-tag":
        if not args.标签.strip():
            search_parser.error("标签不能为空")
        from clipnest.collections import CollectionStore

        database_path = args.db_path or os.environ.get(
            "CLIPNEST_DB_PATH", "clipnest.sqlite3"
        )
        store = CollectionStore(database_path)
        try:
            clips = store.list_clips(tag=args.标签)
        finally:
            store.close()

        if not clips:
            print(f"未找到带有标签「{args.标签}」的剪藏。")
            return

        print(f"找到 {len(clips)} 条带有标签「{args.标签}」的剪藏：")
        for clip in clips:
            clip_id = clip["id"]
            tags = "、".join(str(tag) for tag in clip["tags"])
            print(f"- 标题：{clip['title']}")
            print(f"  ID：{clip_id}")
            print(f"  标签：{tags}")
            print(
                f"  打开入口：http://127.0.0.1:8000/?clip={clip_id}"
                "（先运行 python -m clipnest 启动服务）"
            )
        return

    if args.db_path:
        os.environ["CLIPNEST_DB_PATH"] = args.db_path
    uvicorn.run(
        "clipnest.app:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
    )


if __name__ == "__main__":
    main()
