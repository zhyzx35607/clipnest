"""简体中文命令行入口。"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

import uvicorn


class ChineseHelpFormatter(argparse.HelpFormatter):
    def _format_usage(self, usage, actions, groups, prefix):
        if prefix is None:
            prefix = "用法："
        return super()._format_usage(usage, actions, groups, prefix)


def _format_tag_names(tags: list[str]) -> str:
    """Format tags for Chinese CLI messages while keeping the values quoted."""

    quoted_tags = [f"「{tag}」" for tag in tags]
    if len(quoted_tags) == 1:
        return quoted_tags[0]
    return "、".join(quoted_tags[:-1]) + "和" + quoted_tags[-1]


def _format_tag_filter(tags: list[str]) -> str:
    """Describe the exact tag filter used by a command."""

    if len(tags) == 1:
        return f"带有标签{_format_tag_names(tags)}"
    return f"同时带有标签{_format_tag_names(tags)}（AND）"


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
        help="按一个或多个精确标签查找剪藏（多个标签需同时匹配，AND）",
        description=(
            "按一个或多个标签查找剪藏，并显示可在网页界面打开的入口。"
            "多个标签采用 AND，剪藏需同时包含全部标签。"
        ),
        add_help=False,
        formatter_class=ChineseHelpFormatter,
    )
    search_options = search_parser.add_argument_group("选项")
    search_arguments = search_parser.add_argument_group("参数")
    search_options.add_argument("-h", "--help", action="help", help="显示此帮助信息并退出")
    search_arguments.add_argument(
        "标签",
        nargs="+",
        metavar="标签",
        help="一个或多个要精确匹配的标签；多个标签需同时匹配（AND）",
    )
    search_options.add_argument(
        "--db-path",
        metavar="数据库文件路径",
        default=argparse.SUPPRESS,
        help="SQLite 数据库文件路径；也可使用 CLIPNEST_DB_PATH",
    )

    export_parser = commands.add_parser(
        "export-snippets",
        help="按一个或多个精确标签将代码片段导出为 Markdown（多个标签需同时匹配，AND）",
        description=(
            "筛选带指定标签的代码片段，并将 Markdown 写入指定文件。"
            "多个标签采用 AND，代码片段需同时包含全部标签。"
        ),
        add_help=False,
        formatter_class=ChineseHelpFormatter,
    )
    export_options = export_parser.add_argument_group("选项")
    export_arguments = export_parser.add_argument_group("参数")
    export_options.add_argument("-h", "--help", action="help", help="显示此帮助信息并退出")
    export_arguments.add_argument(
        "标签",
        nargs="+",
        metavar="标签",
        help="一个或多个要精确匹配的标签；多个标签需同时匹配（AND）",
    )
    export_options.add_argument(
        "--output",
        metavar="文件路径",
        required=True,
        help="Markdown 导出文件路径",
    )
    export_options.add_argument(
        "--db-path",
        metavar="数据库文件路径",
        default=argparse.SUPPRESS,
        help="SQLite 数据库文件路径；也可使用 CLIPNEST_DB_PATH",
    )

    html_export_parser = commands.add_parser(
        "export-snippets-html",
        help="按一个或多个精确标签导出可离线浏览的 HTML 代码合集",
        description=(
            "筛选带指定标签的代码片段，并生成可离线打开的单文件 HTML 合集。"
            "多个标签采用 AND，代码片段需同时包含全部标签。"
        ),
        add_help=False,
        formatter_class=ChineseHelpFormatter,
    )
    html_export_options = html_export_parser.add_argument_group("选项")
    html_export_arguments = html_export_parser.add_argument_group("参数")
    html_export_options.add_argument("-h", "--help", action="help", help="显示此帮助信息并退出")
    html_export_arguments.add_argument(
        "标签",
        nargs="+",
        metavar="标签",
        help="一个或多个要精确匹配的标签；多个标签需同时匹配（AND）",
    )
    html_export_options.add_argument(
        "--output",
        metavar="文件路径",
        required=True,
        help="HTML 导出文件路径",
    )
    html_export_options.add_argument(
        "--db-path",
        metavar="数据库文件路径",
        default=argparse.SUPPRESS,
        help="SQLite 数据库文件路径；也可使用 CLIPNEST_DB_PATH",
    )

    import_parser = commands.add_parser(
        "import-markdown",
        help="从 Markdown 文件导入代码片段",
        description="从 Markdown 文件导入代码片段，并保存到 ClipNest 数据库。",
        add_help=False,
        formatter_class=ChineseHelpFormatter,
    )
    import_options = import_parser.add_argument_group("选项")
    import_arguments = import_parser.add_argument_group("参数")
    import_options.add_argument("-h", "--help", action="help", help="显示此帮助信息并退出")
    import_arguments.add_argument(
        "markdown_file",
        metavar="Markdown文件",
        help="要导入的 Markdown 文件路径",
    )
    import_options.add_argument(
        "--db-path",
        metavar="数据库文件路径",
        default=argparse.SUPPRESS,
        help="SQLite 数据库文件路径；也可使用 CLIPNEST_DB_PATH",
    )

    args = parser.parse_args()

    if args.command == "search-tag":
        tags = [tag.strip() for tag in args.标签]
        if any(not tag for tag in tags):
            search_parser.error("标签不能为空")
        from clipnest.collections import CollectionStore

        database_path = args.db_path or os.environ.get(
            "CLIPNEST_DB_PATH", "clipnest.sqlite3"
        )
        store = CollectionStore(database_path)
        try:
            clips = store.list_clips(tags=tags)
        finally:
            store.close()

        tag_filter = _format_tag_filter(tags)
        if not clips:
            print(f"未找到{tag_filter}的剪藏。")
            return

        print(f"找到 {len(clips)} 条{tag_filter}的剪藏：")
        for clip in clips:
            clip_id = clip["id"]
            clip_tags = "、".join(str(tag) for tag in clip["tags"])
            print(f"- 标题：{clip['title']}")
            print(f"  ID：{clip_id}")
            print(f"  标签：{clip_tags}")
            print(
                f"  打开入口：http://127.0.0.1:8000/?clip={clip_id}"
                "（先运行 python -m clipnest 启动服务）"
            )
        return

    if args.command == "export-snippets":
        tags = [tag.strip() for tag in args.标签]
        if any(not tag for tag in tags):
            export_parser.error("标签不能为空")
        from clipnest.bundle_export import BundleExportService
        from clipnest.collections import CollectionStore

        database_path = args.db_path or os.environ.get(
            "CLIPNEST_DB_PATH", "clipnest.sqlite3"
        )
        store = CollectionStore(database_path)
        try:
            clips = store.list_clips(tags=tags)
            snippets = [
                clip
                for clip in clips
                if str(clip.get("source_type", ""))
                .lower()
                .replace("-", "_")
                .replace(" ", "_")
                in {"code", "code_snippet"}
            ]
            if snippets:
                export_file = BundleExportService(store).export(
                    [clip["id"] for clip in snippets], "markdown"
                )
                markdown = export_file.content.decode("utf-8")
            else:
                tag_filter = _format_tag_filter(tags)
                if len(tags) == 1:
                    markdown = (
                        "# 代码片段导出\n\n"
                        f"标签：{tags[0]}\n\n"
                        "没有找到带有此标签的代码片段。\n"
                    )
                else:
                    markdown = (
                        "# 代码片段导出\n\n"
                        f"筛选条件：{tag_filter}\n\n"
                        f"没有找到{tag_filter}的代码片段。\n"
                    )
        finally:
            store.close()

        output_path = Path(args.output)
        output_path.write_text(markdown, encoding="utf-8")
        if not snippets:
            tag_filter = _format_tag_filter(tags)
            print(
                f"未找到{tag_filter}的代码片段；"
                f"已写入无匹配结果的 Markdown：{output_path}"
            )
            return

        tag_filter = _format_tag_filter(tags)
        print(f"已将 {len(snippets)} 条{tag_filter}的代码片段导出到：{output_path}")
        return

    if args.command == "export-snippets-html":
        tags = [tag.strip() for tag in args.标签]
        if any(not tag for tag in tags):
            html_export_parser.error("标签不能为空")
        from clipnest.collections import CollectionStore
        from clipnest.snippet_gallery import render_snippet_gallery

        database_path = args.db_path or os.environ.get(
            "CLIPNEST_DB_PATH", "clipnest.sqlite3"
        )
        store = CollectionStore(database_path)
        try:
            clips = store.list_clips(tags=tags)
            snippets = [
                clip
                for clip in clips
                if str(clip.get("source_type", ""))
                .lower()
                .replace("-", "_")
                .replace(" ", "_")
                in {"code", "code_snippet"}
            ]
            gallery = render_snippet_gallery(snippets)
        finally:
            store.close()

        output_path = Path(args.output)
        output_path.write_text(gallery, encoding="utf-8")
        tag_filter = _format_tag_filter(tags)
        if not snippets:
            print(
                f"未找到{tag_filter}的代码片段；"
                f"已写入含空结果提示的 HTML：{output_path}"
            )
            return
        print(f"已将 {len(snippets)} 条{tag_filter}的代码片段导出到：{output_path}")
        return

    if args.command == "import-markdown":
        markdown_path = Path(args.markdown_file)
        try:
            markdown = markdown_path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError) as exc:
            import_parser.error(f"无法读取 Markdown 文件「{markdown_path}」：{exc}")

        from clipnest.collections import CollectionStore
        from clipnest.snippet_markdown_import import import_markdown_snippets

        database_path = args.db_path or os.environ.get(
            "CLIPNEST_DB_PATH", "clipnest.sqlite3"
        )
        store = CollectionStore(database_path)
        try:
            result = import_markdown_snippets(markdown, store)
        finally:
            store.close()

        imported_count = result["imported_count"]
        unrecognized = result["unrecognized"]
        if imported_count:
            print(f"已导入 {imported_count} 条代码片段。")
        else:
            print("未识别到可导入的 Markdown 代码片段。")
        if unrecognized:
            print(f"无法识别或已跳过 {len(unrecognized)} 项：")
            for diagnostic in unrecognized:
                print(f"- {diagnostic}")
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
