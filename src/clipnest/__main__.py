"""简体中文命令行入口。"""

from __future__ import annotations

import argparse
import os

import uvicorn


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="python -m clipnest",
        description="启动 ClipNest 本地剪藏与模板管理服务。",
        add_help=False,
    )
    parser.add_argument("-h", "--help", action="help", help="显示此帮助信息并退出")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址（默认：127.0.0.1）")
    parser.add_argument("--port", type=int, default=8000, help="监听端口（默认：8000）")
    parser.add_argument("--reload", action="store_true", help="开发时监视文件变化并自动重启")
    parser.add_argument("--db-path", help="SQLite 数据库文件路径；也可使用 CLIPNEST_DB_PATH")
    args = parser.parse_args()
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
