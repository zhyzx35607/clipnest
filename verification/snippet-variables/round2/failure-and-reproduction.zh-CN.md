# 片段变量 CI 失败记录与复现

- 失败运行：https://github.com/zhyzx35607/clipnest/actions/runs/50210143077
- 失败提交：`8a63354e3f07eacb2b8ae1b9c89241c8163d9534`
- 失败作业：`checks`（作业 ID `154852346128`），失败步骤为 `ruff check .`。
- 首个异常：`scripts/smoke_snippet_variables.py:85:5`，Ruff `F841`：`before_text` 被赋值但从未使用。
- 失败运行与作业元数据已由公开 Actions API 确认。GitHub 日志压缩包接口返回 HTTP 403（需要仓库管理员权限），因此以下本地复现输出作为首个异常的可复现诊断保存于 `failed-ruff-reproduction.log`。

## 本地复现

仓库本地已存在失败提交的 detached worktree，可运行：

```sh
cd /tmp/clipnest-ci-failure-8a63354
ruff check .
```

预期退出码为 `1`，并报告上述单个 `F841`。也可从本仓库重新建立失败版本 worktree：

```sh
git worktree add --detach /tmp/clipnest-ci-failure-8a63354 8a63354e3f07eacb2b8ae1b9c89241c8163d9534
(cd /tmp/clipnest-ci-failure-8a63354 && ruff check .)
```

## 根因与修复

远端运行的首个红灯来自新增浏览器烟测未使用 `before_text` 基线快照。烟测已将其用于填充前后正文和历史不变性断言，修复了 `F841`，没有跳过或放宽测试。

随后运行真实浏览器烟测时，历史恢复断言复现了另一个产品缺陷：填写变量后恢复历史，重新生成的变量输入框仍带着旧值。`openClip()` 会重置变量状态，但版本恢复处理器此前没有重置 `activeCodeDetailValues`；恢复正文后 `renderCodeDetailFields()` 因而再次填入旧值。修复是在恢复历史成功后、重新渲染变量字段前清空该瞬态映射。浏览器烟测保留并强化对清空输入、未填充结果、禁用复制、服务端正文及历史内容的验证。

## 产品缺陷本地复现

在包含新增恢复断言、尚未包含产品修复的工作树上执行：

```sh
python scripts/smoke_snippet_variables.py
```

真实服务与 Chromium 会在历史恢复后首个字段断言失败：`textarea[data-code-detail-field="姓名"].input_value() == ""`。修复后应完整通过该烟测，并产生 `.smoke-temp/snippet-variables/06-history-restored.png` 等界面证据。完整 CI 复验使用 `TMPDIR=/tmp bash verification/snippet-variables/round2/run-ci-workflow-commands.sh`，以避免 Chromium 在深层工作目录创建过长 socket 路径。
