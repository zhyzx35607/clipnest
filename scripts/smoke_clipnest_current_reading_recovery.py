#!/usr/bin/env python3
"""通过真实 ClipNest 服务和 Chromium 验证当前阅读位置恢复。"""

from __future__ import annotations

import argparse
import sys
import traceback

from smoke_clipnest_filtered_reading import (
    TeeStream,
    evidence_directory,
    run_smoke,
    temp_root,
)


def main() -> None:
    if not __debug__:
        raise RuntimeError("烟测必须启用全部 assert，不能使用 python -O 或 PYTHONOPTIMIZE。")

    parser = argparse.ArgumentParser(
        description="验证筛选后连续阅读并返回当前阅读位置。"
    )
    parser.add_argument(
        "--artifacts-dir",
        help="证据目录的父目录，必须位于 TMPDIR 内（默认直接使用 TMPDIR）",
    )
    args = parser.parse_args()

    evidence_dir = evidence_directory(args.artifacts_dir, temp_root())
    run_log_path = evidence_dir / "run.log"
    original_stdout = sys.stdout
    original_stderr = sys.stderr
    with run_log_path.open("w", encoding="utf-8") as run_log:
        sys.stdout = TeeStream(original_stdout, run_log)
        sys.stderr = TeeStream(original_stderr, run_log)
        try:
            print(f"烟测证据目录：{evidence_dir}", flush=True)
            run_smoke(evidence_dir)
            print(
                "当前阅读位置恢复烟测通过：筛选、详情连续阅读、返回焦点/滚动恢复及数据库只读均已验证。",
                flush=True,
            )
        except BaseException:
            traceback.print_exc()
            raise
        finally:
            sys.stdout.flush()
            sys.stderr.flush()
            sys.stdout = original_stdout
            sys.stderr = original_stderr

    print(f"脱敏合成数据证据已保存：{evidence_dir}")


if __name__ == "__main__":
    main()
