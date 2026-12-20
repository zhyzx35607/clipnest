# 浏览器书签导入审查补充（Round 3）

本轮只补充审查材料，不改产品功能代码。以下按提交顺序列出实际差异、旧新烟测断言对应关系，以及可复核的浏览器、SQLite 和 CI 证据。

## 两次提交的实际差异

### `3bdf057`：功能接入与烟测替换

提交统计为 **5 个文件，新增 577 行、删除 362 行**：

- `.github/workflows/ci.yml` 增加 `验证浏览器书签 HTML 预览与迁入` 步骤，实际运行 `python scripts/smoke_browser_bookmark_import.py`（工作流第 82–83 行）。
- 删除旧烟测 `scripts/smoke_bookmark_html_import.py`（350 行）；新增 `scripts/smoke_browser_bookmark_import.py`（551 行）。旧脚本只在空库里导入两个新 URL；新脚本用真实 Chromium、预置数据库收藏、取消/确认/重复导入/重启和 SQLite 全表快照验证整条流程。
- `src/clipnest/static/index.html` 接入取消预览按钮及其状态控制；浏览器页面调用预览、确认 API，成功后显示“查看剪藏列表”入口。此提交的网页差异还调整了对无效/不支持项目的文案。
- 同一提交更新 `README.md` 介绍该导入能力。

工作流增量的实际内容：

```yaml
- name: 验证浏览器书签 HTML 预览与迁入
  run: python scripts/smoke_browser_bookmark_import.py
```

网页接入的关键代码（对应 `src/clipnest/static/index.html:4898`、`:4918`、`:4943`）：

```js
document.querySelector("#cancelBookmarkImport").addEventListener("click", () => {
  bookmarkImportReadId += 1;
  bookmarkImportHtml = "";
  document.querySelector("#bookmarkImportFile").value = "";
  document.querySelector("#bookmarkImportStatus").textContent = "已取消预览；收藏库未发生更改。";
  clearBookmarkImportPreview();
  updateBookmarkImportControls();
});

const preview = await request("/api/bookmark-import/preview", { method: "POST", ... });
const result = await request("/api/bookmark-import/confirm", { method: "POST", ... });
document.querySelector("#bookmarkImportReturn").hidden = false;
await refresh();
```

页面上对应的 `取消预览` 按钮和隐藏的 `查看剪藏列表` 链接位于 `src/clipnest/static/index.html:741`–`:752`。预览只调用 `/api/bookmark-import/preview`；确认才调用 `/api/bookmark-import/confirm`；确认成功后显示列表入口并刷新，不在预览或取消处理器中写库。

### `9039ae3`：修正实跑烟测并归档证据

提交统计为 **15 个文件，新增 664 行、删除 62 行**，没有生产代码改动：更新 `scripts/smoke_browser_bookmark_import.py`，新增 Round 2 说明、实跑记录、日志、SQLite 快照、HTML fixture、精确 CI runner、脱敏扫描记录和截图。

实际烟测修正包括：把临时书签目标 URL 作为运行时值纳入 API/SQLite 期望，显式核对收藏数量；SQLite 快照覆盖数据库中的全部表；预览前后比较快照；为被测服务安装出站连接审计；补上取消、搜索后打开详情及重复导入的浏览器流程。原 CI 失败摘要指出，旧期望漏掉预置收藏和动态回环目标，实际是烟测断言错误，而不是导入失败（`verification/browser-bookmark-import/round2/initial-ci-failure-summary.txt`）。

关键新断言可在 `scripts/smoke_browser_bookmark_import.py:177`–`:223`、`:384`–`:449`、`:450`–`:507`、`:607`–`:672` 复核：全表快照、预览/取消、确认后的结果入口、重复确认、重启持久化以及浏览器和服务端网络审计均在脚本中有明确断言。

## 删除与新增烟测的断言对应

| 旧烟测（已删除） | 新烟测及变化 |
| --- | --- |
| 旧脚本 `assert_imported_list` 直接把 `/api/clips` 与仅含本次两个导入项的 `EXPECTED_CLIPS` 比较（旧文件第 134–142 行）。 | 新脚本按 `include_imported` 分别检查“仅预置收藏”与“预置 + 两条本次新增 + 动态回环目标”，同时核对数量、标签和空 collections（`scripts/smoke_browser_bookmark_import.py:194`–`:223`）。避免预置数据被旧期望误判。 |
| 预览后要求 `/api/clips` 数量为 0（旧文件第 286–295 行）。 | 先播种一条已有收藏；每次预览直接比较 SQLite 全表快照，取消后再比较取消前/后的快照。新要求是“预览/取消不写、不删已有数据”，而非“空库”（新脚本第 384–402、607–617 行）。 |
| 用文件内重复 URL 验证重复预览状态，确认时新增 2、跳过 2（旧文件第 259–304 行）。 | 五项 fixture 包含两条新书签、文件内重复、命中数据库已有收藏的重复和一项不支持 URL；首次确认新增 2、更新 0、跳过 3。URL 判重沿用现有精确字符串能力，未声称测试 URL 归一化（新脚本第 24–33、404–460、623–627 行）。 |
| 检查导入后的 tag 和不创建 collections；读取 SQLite 并重启后检查列表（旧文件第 134–157、319–346 行）。 | 仍检查 REST 列表、tags 模式不创建 collections、SQLite 持久化和重启可见；此外快照新增在预览、取消、重复确认、重启间逐表比较（新脚本第 211–249、623–654 行）。 |
| 点击返回列表后只检查导入列表；没有取消、重复确认或详情导航断言。 | 确认后点击“查看剪藏列表”，检查 3 条卡片；按导入 URL 搜索到唯一结果，点开并核对详情标题和链接（新脚本第 462–484 行）。重复导入后新增/更新均为 0、跳过 5（第 493–507 行）。 |
| 没有书签 URL 抓取、跨源请求或服务端出站网络审计。 | 浏览器请求监听、回环目标服务器命中列表和服务端连接/解析审计均要求为空（新脚本第 310–327、663–672 行）。 |

旧烟测还检查了浏览器错误、重启后的列表和基础 SQLite 内容；这些能力由新烟测保留并加强，而不是移除。

## 实跑关键证据

`verification/browser-bookmark-import/round2/browser-smoke.log` 的实际输出：

```text
PASS: 预览及取消均未改变 SQLite 全表快照，且仅保留预置收藏
PASS: 确认新增 2 条并跳过 3 条，文件夹标签正确，返回结果可搜索并直达详情
PASS: 重复导入新增及更新均为 0、跳过 5 条，SQLite 全表快照不变
PASS: 重启服务后收藏列表仍可见 3 条收藏，SQLite 全表快照不变
PASS: 浏览器与服务端均未发起书签网址、远程抓取或模型请求
```

### SQLite 前后对比

`verification/browser-bookmark-import/round2/database-snapshots.json` 保存脚本实跑的快照。为避免复述临时端口、运行时间和随机标识，这里只摘录关键计数与标签：

| 阶段 | `clips` | `clip_tags` | 关键内容 |
| --- | ---: | ---: | --- |
| `before_cancel` | 1 | 1 | 仅有预置“数据库已有收藏”及“预置标签” |
| `after_cancel` | 1 | 1 | 与 `before_cancel` 全表内容相同 |
| `after_import` | 3 | 3 | 新增“中文收藏：开发手册”和“迁移操作指南”；两条导入标签分别是“工程 / 子目录”和“工程 / 参考资料”；collections 为空 |
| `after_repeat` | 3 | 3 | 与 `after_import` 全表相同；新增 0、更新 0、跳过 5 |
| `after_restart` | 3 | 3 | 与 `after_import` 全表相同，列表仍可见 |

独立的“取消”阶段验证了预览再取消无任何 SQLite 表变更；确认阶段证明既有收藏不被重复插入，新增记录继续通过现有 `clip_tags` 能力写入文件夹路径标签，没有新建 collection。该浏览器实跑只覆盖 `tags`/`skip` 默认路径，不把 collections 或 `update` 模式表述为浏览器覆盖。

网络边界证据是三项空结果：浏览器跨源请求 `[]`、本地书签目标监测服务器请求 `[]`、服务端出站连接或非回环解析尝试“无”。这表示本烟测没有从浏览器或被测服务发起书签 URL 抓取、远程抓取或模型请求。

导入结果入口的成功路径也经过真实 Chromium：确认成功后点击 `查看剪藏列表`，列表出现 3 项；搜索导入 URL 后只显示匹配卡片，打开详情并核对标题及链接。`round2/screenshots/` 保存预览、取消、导入列表、详情和重启列表截图。

## 精确 CI 与扫描

Round 2 归档 runner `verification/browser-bookmark-import/round2/run-ci-exact.sh` 按 `.github/workflows/ci.yml` 的顺序执行安装、编译、pytest、ruff 和全部 smoke 命令；本地重跑命令为：

```bash
python -m venv /tmp/clipnest-round3-ci-venv
PATH=/tmp/clipnest-round3-ci-venv/bin:$PATH TMPDIR=/tmp \
  bash verification/browser-bookmark-import/round2/run-ci-exact.sh
```

Round 2 的 `secret-scan.log` 记录了暂存改动、证据文本及 SQLite 文本字段扫描为 0 命中，并通过 `git diff --check`；未读取或复制本机凭证配置文件。Round 3 的 `verification/browser-bookmark-import/round2/run-ci-exact.sh` 已补上 e34 新增的真实应用恢复烟测，避免 runner 漏跑工作流新增命令。Round 3 的实际输出、各必需检查和 `head_sha` 绑定将在下节记录。

## e34d52b 审查证据（Round 3）

本节专门对应 `e34d52ba4a0a8c5a23ad76aca65ca62e0593f4f3`，不把旧提交或旧 CI 结果冒充为该 SHA 的检查结果。`git show --stat` 的实际统计是 **15 个文件，新增 1,056 行、删除 3 行**（包括新脚本、两份原始失败日志及浏览器/数据库证据）。没有改动导入 API 或生产导入实现。

### 该提交改了什么

- **工作流**：`.github/workflows/ci.yml` 在既有书签烟测前新增 `python scripts/smoke_clipnest_bookmark_ci_recovery.py`，保留 `python scripts/smoke_browser_bookmark_import.py`，并用 `actions/upload-artifact@v4` 在 `always()` 条件下上传 `verification/browser-bookmark-import/recovery/real-browser`。旧 `round2/full-ci-checks.log` 中的末尾 SHA 是 `2ee6a68f8ff1a91bd2ca28a4415c58a7b669de8d`，**不是** e34；它只能作为历史记录。
- **既有浏览器烟测**：`scripts/smoke_browser_bookmark_import.py` 的 e34 diff 只有 4 行：在建立临时目录之前把 `os.environ["TMPDIR"]` 和 `tempfile.tempdir` 都固定为 `/tmp`；运行记录命令从带外部 `TMPDIR=/tmp` 前缀改为脚本本身的命令。e34 **没有改既有业务断言**：烟测仍检查预览/取消全表只读、已有记录保留、确认导入与文件内/库内重复跳过、标签、重复提交、重启持久化、UI 搜索/详情及无外连。旧与新烟测的断言沿革和通过日志见前文；相关现行断言位于该脚本 `run_browser_check`、`assert_imported_list` 与 `main` 中。
- **新增恢复脚本**：`scripts/smoke_clipnest_bookmark_ci_recovery.py` 启动真实 ClipNest ASGI 应用和临时 SQLite，先播种一条已存在收藏，再用 Playwright/Chromium 上传 HTML，在设置页执行预览及 UI 确认。预览前后用包含所有 SQLite 表的 `database_snapshot()` 比较，确认后分别核对 UI/API/SQLite 中的收藏、标签、collections 和 membership。此脚本不替代原有长流程烟测，而是独立复现真实应用迁入路径并留下可上传证据。
- **README**：`README.md:199` 明确完整文件夹路径是一个标签；选择收藏集时也写标签并按完整路径建/复用单个收藏集；准确网址相等才判重；说明 update 模式保留 ID/正文、更新标题/备注/标签以及收藏集归属行为。`README.md:200` 补充预览不写入和 100 条显示上限；`:203` 补充仅接受格式有效且不含账号密码的 HTTP(S) 地址，以及按文件夹路径标签搜索。以上是实际文字变更，不是新功能实现。

### 原始失败与最小复现

原始日志 `verification/browser-bookmark-import/initial-failure-reproduction.log` 记录当时的 `TMPDIR=/data/factory-tmp/auto-20261220-clipnest-bookmark-preview-ci-recovery`。根因定位在日志的 Chromium launch 输出：Playwright 将 profile 建在该长临时路径下，Chromium 随后报 `FATAL ... Socket path too long: .../org.chromium.Chromium.*/SingletonSocket` 并 SIGABRT；Playwright 的 `TargetClosedError` 是浏览器进程崩溃后的结果，不是迁入接口失败。与之对应，`scripts/smoke_browser_bookmark_import.py` 现将 Python 的缓存 tempdir 和进程环境都设成 `/tmp`，让 Playwright profile 的 Unix socket 路径短于系统限制。

最小复现需用修复前的脚本（修复后的脚本会主动覆盖 `TMPDIR`），执行：

```bash
git worktree add --detach /tmp/clipnest-bookmark-import-pre-e34 e34d52ba4a0a8c5a23ad76aca65ca62e0593f4f3^
cd /tmp/clipnest-bookmark-import-pre-e34
TMPDIR=/data/factory-tmp/auto-20261220-clipnest-bookmark-preview-ci-recovery \
  python scripts/smoke_browser_bookmark_import.py
```

该命令在相同 Linux/Chromium 环境下会在 `chromium.launch()` 失败，并出现上述 `SingletonSocket` 过长错误。原始完整堆栈已经随 e34 提交存档；修复后只需运行 `python scripts/smoke_browser_bookmark_import.py`，脚本会将 Chromium tempdir 收敛到 `/tmp`。

### 真实浏览器及 SQLite 回放

`verification/browser-bookmark-import/recovery/real-browser/` 是 e34 新增恢复脚本的实跑输出。`run.log` 记录三条 PASS；`preview.png` 与 `confirmed-list.png` 分别显示真实 Chromium 的上传预览和确认后列表；`database-verification.json` 保存请求响应、浏览器请求与最终数据库行；`database-snapshots.json` 保存确认前/后的数据库表快照。回放结果如下：

| 阶段/断言 | 实际结果 |
| --- | --- |
| 上传并预览 | 浏览器选择测试 HTML 并 POST `/api/bookmark-import/preview`；总计 4 项：有效 3、无效 1，重复 2、可导入 1；默认 `tags`/`skip`，嵌套目录显示为“工程 / 参考资料”。 |
| 预览写入核验 | 脚本在真实 UI 预览请求前保存所有 SQLite 表快照，请求完成后立即比较且相等；播种的 1 条既有收藏和“预置标签”没有变化。 |
| UI 确认 | 点击“确认导入”后响应为新增 1、更新 0、跳过 3；跳过的是文件内重复、库内已有网址和无效 URL。页面显示完成状态并进入剪藏列表。 |
| 最终 DB 核验 | `clips` 两行（原“预置收藏”及新增“CI 恢复验证书签”）；`clip_tags` 两行（“预置标签”及“工程 / 参考资料”）；`collections` 和 `clip_collections` 均为空。API 与 SQLite 的 URL、标题和标签一致。 |

因此证据覆盖了“真实浏览器上传 → 预览 → 预览零写入 → 确认迁入 → SQLite 对账”，也覆盖文件夹标签、文件内重复、库内重复及无效地址的既有处理行为。更长的旧浏览器烟测仍独立检查两条新增、多项跳过、重复提交与重启，避免把新恢复 smoke 的窄覆盖说成全部导入模式覆盖。

### e34 的 CI 绑定

Round 3 runner 逐项镜像 `.github/workflows/ci.yml` 的 `run:` 命令顺序，包括新增恢复脚本；本地不能执行 GitHub 的 `actions/cache` 或 artifact 上传 action，但 recovery 目录已存在且包含工作流指定路径的证据文件。创建 venv 后的运行命令为：

```bash
PATH=/tmp/clipnest-round3-ci-venv/bin:$PATH TMPDIR=/tmp \
  bash verification/browser-bookmark-import/round2/run-ci-exact.sh \
  2>&1 | tee /tmp/clipnest-round3-exact-ci-e34d52b.log
```

**结果表只在该 runner 全部退出码为 0 且尾行精确打印 `CI_GREEN head_sha=e34d52ba4a0a8c5a23ad76aca65ca62e0593f4f3` 后才成立。** 该输出列出 compileall、pytest、ruff，以及 workflow 的 18 个 smoke 命令（包括恢复脚本和原浏览器烟测）；任何一项失败都由 `set -euo pipefail` 传播，不会打印绿灯标记。执行完成后在此列出全部逐项结果和 pytest 计数。
