# 浏览器书签迁移烟测复核（Round 2）

## 首次 CI 失败与修复

- 原失败提交：`3bdf057d0529962f429f5c14eca488a22da683ae`，CI run `50600474075`，job `156134020729`。该 job 在代码编译、pytest、ruff 和之前的烟测均通过后，失败于“验证浏览器书签 HTML 预览与迁入”。
- 真实错误是烟测自己的 `assert_imported_list(base_url)` 仍只期望本次导入的文档 URL；实际数据库还包含烟测预先插入的收藏和一个新导入的动态本地目标 URL。不是产品导入失败。
- 修复只改浏览器烟测：按实际本地目标 URL 核对预置和导入收藏，核对精确数量、标签、SQLite 持久化，并在预览、取消、重复导入及重启间比较所有 SQLite 表。生产代码没有修改。
- 原 CI 首错可从摘要复核：实际 API 有 3 条收藏（迁移操作指南、动态本地目标、数据库已有收藏），旧期望仅含迁移操作指南。

## 旧、新烟测覆盖对照

- 被删除的 `scripts/smoke_bookmark_html_import.py` 使用 4 个 HTML 项：2 个新 URL、1 个文件内重复 URL、1 个 `javascript:` 无效项；它覆盖预览分类、预览确认前 API 收藏为空、重复项状态/归档路径、嵌套文件夹路径、无效项、导入结果/标签/空 collections、SQLite 持久化、重启可见及页面错误和 5xx。
- 旧烟测**不**覆盖已有数据库收藏判重、取消按钮、重复确认、搜索/详情导航，也不比较取消前后完整 SQLite 状态。
- 新烟测保留上述关键预览分类、文件内判重、嵌套路径、无效项、tags 模式、SQLite、重启及浏览器错误检查；并新增预置收藏判重、预览前后全表快照、取消不写库、重复预览/确认不变、搜索后可直达导入详情、浏览器跨源请求及服务端出站连接审计。
- 新夹具含 5 项：2 个新 URL、1 个文件内重复、1 个命中预置收藏的重复、1 个不安全 URL。首次确认新增 2、更新 0、跳过 3；重复导入可导入数 0、重复数 4、无效数 1，确认新增 0、更新 0、跳过 5。
- 默认文件夹模式为 `tags`：`工程 / 子目录` 和 `工程 / 参考资料` 均按完整路径成为标签，预置标签保留且不创建 collections。判重沿用现有 URL 精确字符串规则，parser 只清理 URL 首尾空白；不声称测试了 URL 归一化。
- 该浏览器实跑只覆盖默认 tags/skip 流程；collections 和更新模式仍由既有 API 单测覆盖，不把它们表述为浏览器覆盖。

## 实际运行证据

- `浏览器导出格式测试书签.html` 是本烟测实际交给 Chromium 的完整 Netscape 书签 HTML 输入；它是可复核的受控导出格式样本，不是从个人浏览器配置复制的私人书签，也不宣称由浏览器 UI 导出。
- `clipnest.sqlite3` 是实跑生成的临时 SQLite 数据库；动态目标仅绑定回环地址。HTML、数据库、记录和浏览器截图均仅含受控烟测数据。
- `browser-run-record.txt` 记录 Python/Chromium 版本、断言开启状态、零跨源请求、零目标命中和零服务端出站尝试。`database-snapshots.json` 包含取消前后、首次导入、重复确认和重启后的全表快照。
- `screenshots/` 保存真实 Chromium 的预览、取消、导入列表、导入详情和重启列表截图。
- `browser-smoke.log` 保存独立烟测完整通过输出。`run-ci-exact.sh` 从工作流逐条复制全部 shell 命令（含有界 apt 安装），用于在仓库根目录复跑。宿主机系统 Python 启用 PEP 668，故先创建 `/tmp/clipnest-round2-ci-venv`，再以 `PATH=/tmp/clipnest-round2-ci-venv/bin:$PATH TMPDIR=/tmp bash verification/browser-bookmark-import/round2/run-ci-exact.sh` 执行原命令；完整工作流输出保存在仓库外的 `/tmp/clipnest-round2-exact-ci.log`，不归档到仓库。
- 初始失败记录仅保存了清理过的首错摘要，不包含 GitHub 原始日志中的 runner 环境变量。
- `secret-scan.log` 保存提交证据前对仓库改动、证据文本、SQLite/HTML 文本字段的敏感模式检查及差异空白检查结果；本机凭证配置文件未读取，也未复制进仓库。
