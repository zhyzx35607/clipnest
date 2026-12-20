# 重复收藏合并修复与验证（Round 2）

## 根因与修复

`src/clipnest/collections/store.py` 的重复收藏合并安全校验曾把每条剪藏独立生成的 `bundle_id` 当作正文/来源/状态冲突字段。不同记录因此被错误拒绝，正常合并返回 HTTP 409；同一通用错误也会遮蔽“关联收藏集不可安全合并”的专用保护错误。修复仅从 `preserved_fields` 删除 `bundle_id`，保留正文、来源、完成状态、归档状态和收藏状态等原有冲突检查；没有改动测试断言或 CI workflow。

`pytest-initial.log` 保存了修复前完整 pytest 失败输出（2 failed、130 passed、58 subtests passed），分别对应重复收藏合并 API 和关联收藏集保护测试。修复后相邻回归用例为 9 passed，完整 pytest 为 132 passed、58 subtests passed。完整本地 CI 输出见 `ci-full-green.log`；首次完整执行遇到长 `TMPDIR` 导致 Chromium socket 路径过长，随后用短临时目录重跑，所有 workflow 检查和 smoke 均通过（末尾 `CI_GREEN`）。

## 浏览器烟测证据

真实 Chromium 烟测脚本：`scripts/smoke_duplicate_bookmark_merge.py`。本次执行通过预览、取消、确认、刷新、搜索和标签筛选检查，并对 SQLite 全表快照进行核验；原始输出见 `duplicate-merge-browser-smoke.log`。

- `browser-evidence/merge-preview.png`：预览含各来源标签及完整多行中文备注；取消操作后数据库快照逐字节相同。
- `browser-evidence/merged-results-after-reload.png`：确认并刷新后只显示保留记录与无关唯一记录，合并标题及三种标签可见。
- `browser-evidence/database-before-cancel.json` 与 `browser-evidence/database-after-cancel.json`：`cmp` 相同，取消没有写入。
- `browser-evidence/database-after-confirm.json`：确认后重复 URL 只剩保留记录 ID 2；标签并集为“共享合并标签”“来源标签甲”“来源标签乙”；备注精确保留为“合并后的备注第一行\n第二行保留中文：标签、来源。”。另一条唯一收藏 ID 3 的标题、URL、备注和标签不变。
- `browser-evidence/clipnest.sqlite3`：可独立核对的最终测试数据库副本；所有记录均为脚本生成的合成数据。

烟测在刷新后分别以 `merge-title-token` 搜索、以“来源标签甲”筛选，均断言只返回保留记录 ID 2，并断言请求到原有 `/api/clips` 列表接口。没有依赖新增测试断言或更改 CI workflow。

## 复现命令与检查

专属真实浏览器烟测命令：

```sh
TMPDIR=/tmp/cmerge-r2 /tmp/clipnest-ci-venv/bin/python scripts/smoke_duplicate_bookmark_merge.py
```

完整 CI 按 `.github/workflows/ci.yml` 中 `checks` job 的步骤及顺序执行；输出记录于 `ci-full-green.log`。初始 pytest 失败已修复，没有删除或放宽测试断言。提交前还执行 `git diff --check` 与 Gitleaks secret scan；两者均无发现。
