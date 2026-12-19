# 搜索正文命中定位复审证据（Round 2）

## 首个失败的真实原因

- `official-failure-pytest-original.log` 是官方 `python -m pytest -q` 失败步骤的完整 stdout/stderr 原始日志（179 行、17,913 字节），从临时目录原样复制并用 `cmp` 验证；SHA-256：`ebcf847da96fedd4153bbb21e5f15f8cc57356c03dc7ec7f9f5c67a435602f75`。
- 首个失败为 `tests/test_snippet_batch_copy.py::SnippetBatchCopyTests::test_selected_snippets_reorder_copy_without_changing_saved_clips`。日志显示测试在 `playwright.chromium.launch()` 启动浏览器时即失败；Chromium 报 `Socket path too long`，套接字路径位于 `/data/factory-tmp/auto-20261219-clipnest-hit-location-root-recovery/.../SingletonSocket`。失败堆栈尚未打开页面、搜索或读取正文，因此不是搜索数据或命中定位断言失败。
- 根因是深层 `TMPDIR` 被继承到 Chromium 用户数据目录，触发 Unix 域套接字路径长度限制。将受影响测试与烟测的 Chromium 临时目录改到 `/tmp` 后，pytest 通过，搜索烟测亦能启动真实 Chromium；这与原始失败堆栈相互印证。

## 浏览器全流程

- `browser-search-hit-full.log` 保存一次未删减的 `python scripts/smoke_search_hit_navigation.py` stdout/stderr 和退出码。烟测报告 `assertions_enabled=True`，先由真实浏览器表单保存中文文章，再搜索 `多命中定位标记`，确认三处 Unicode 码点偏移 `[159, 295, 450]`，逐一进入详情、核对单一精确高亮和完整正文、返回结果列表；另验证代码正文、无结果、XSS 纯文本渲染、浏览器错误与 SQLite 内容不变。
- `screenshots/` 收录同一次运行中的原始浏览器截图：文章保存、搜索结果、三处文章命中详情、代码命中详情和无结果状态。详情截图包含真实可见的高亮标记。
- 烟测逐组输出 PASS 日志并保留所有 `assert`；还明确拒绝 `python -O`，避免优化模式移除断言。`README.md` 对该烟测的行为说明已同步更新。

## 官方 CI 本地复跑

- `run-ci-workflow-commands.sh` 按 `.github/workflows/ci.yml` 的顺序复现所有 shell `run` 块：依赖安装、Playwright Chromium、compileall、完整 pytest、ruff、13 个 smoke，以及 `CI_GREEN head_sha=...`。该脚本不重写或缩减 smoke/测试断言。
- 官方完整日志、退出状态、日志哈希和最终检查结果将在完成该复跑后记录于本目录。
