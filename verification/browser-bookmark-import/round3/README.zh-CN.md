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

第三轮执行的实时完整输出写在仓库外 `/tmp/clipnest-round3-exact-ci.log`；只有脚本最后打印 `CI_GREEN head_sha=...` 才记录为全绿。Round 2 的 `secret-scan.log` 记录了暂存改动、证据文本及 SQLite 文本字段扫描为 0 命中，并通过 `git diff --check`；未读取或复制本机凭证配置文件。Round 3 提交前还会对新增材料和当前改动重跑相同类别检查。
