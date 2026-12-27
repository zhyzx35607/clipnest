# ClipNest

ClipNest 是一款在本机运行的网页剪藏与整理工具。你可以保存网页链接、正文、选中文字、截图和备注，再通过收件箱、标签与收藏集整理内容。数据保存在本机 SQLite 数据库中；浏览器书签也可以从 HTML 文件批量导入，或将收藏集和批量选中的网页链接导出。

## 功能

- 保存网页链接、选中的文字、普通文本或代码片段，并送入收件箱。代码片段可填写可选语言标记；详情页保留缩进与空白，并可一键复制。
- 在“设置”页预览浏览器 HTML 书签的新增、库内已有、文件内重复和目标文件夹；可展开明细或取消，确认后仅导入新网址。
- 将收藏集或批量选择的网页链接导出为 HTML 书签文件，再导入其他浏览器。
- 使用本地浏览器扩展一键保存当前网页标题、网址和可读正文，可编辑正文、选择收藏集，并从成功提示直接打开剪藏。
- 从浏览器书签栏一键剪藏当前网页的标题、网址和可读正文，可在保存前编辑。
- 为剪藏添加和编辑多个标签及备注，并选择收藏集；代码片段的标签也会显示在详情页，可在那里继续管理。
- 打开剪藏详情后，可按当前筛选结果顺序连续浏览上一条和下一条，无需反复返回列表。
- 在收件箱连续整理内容，完成一条后自动进入下一条。
- 按标题、链接、剪藏正文、标签或来源域名查找剪藏；代码片段也可直接按代码正文搜索。
- 将常用关键词或标签筛选保存为搜索主题，之后可再次打开并自动看到新匹配的剪藏。
- 在文字或代码剪藏详情中查找正文完全重复或高度相似的片段，查看标题、标签并逐条打开核对；只提供建议，不会自动删除或合并。
- 在首页代码片段列表收藏常用代码，并筛选已收藏的代码片段。
- 在“设置”页将全部代码片段导出为 JSON 或 ZIP，导入另一份 ClipNest 时保留代码内容和收藏状态。
- 按 URL 查找并分组显示重复收藏，逐条查看详情后手动整理；应用不会自动删除或合并收藏。
- 在收藏列表中跨标签或搜索结果批量选择内容，预览数量和文件名后导出 Markdown、JSON 或含原图与索引的 ZIP 压缩包。
- 在收藏列表中检查已选网页链接的可访问性，并将检查失败项下载为 CSV；检查不会改写本机收藏数据。
- 按标签导出自包含的离线 HTML 代码片段合集，可查看标题、语言和代码并一键复制。
- 从收藏列表或剪藏详情将文字、链接和图片加入收藏集，调整条目顺序、移出条目，并编排成主题阅读页或独立 HTML 文件。
- 从多个收藏集选择摘录，调整导出顺序，预览后下载为 Markdown。
- 将截图收藏到本机数据库，用 Tesseract 在本地识别简体中文和英文；可修订识别结果、复制文字，并通过截图文字搜索原图。
- 将常用剪藏保存为填空模板，填写一次重复字段即可实时预览、复制并保存生成文本。
- 保存网页正文快照；即使原网页失效或断网，也能从剪藏详情阅读已保存的内容。
- 将单条剪藏、收藏集或主题阅读页导出为带目录的 EPUB 电子书，方便离线阅读。
- 使用本机 SQLite 文件保存剪藏和整理状态。

## 安装与运行

需要 Python 3.11 或更高版本。以下命令在项目根目录的 macOS、Linux 或其他 POSIX shell 中运行。虚拟环境与 pip 缓存放在临时目录中：

```sh
export TMPDIR="${TMPDIR:-/tmp}"
export PIP_CACHE_DIR="$TMPDIR/pip-cache"
python3 -m venv "$TMPDIR/venv"
"$TMPDIR/venv/bin/python" -m pip install -r requirements.txt
. "$TMPDIR/venv/bin/activate"
```

后续裸 `python` 命令使用已激活的虚拟环境。新开终端时，先设置与创建虚拟环境时相同的 `TMPDIR`，再运行 `. "$TMPDIR/venv/bin/activate"`。安装后，在项目根目录启动应用：

```sh
export TMPDIR="${TMPDIR:-/tmp}"
PYTHONPATH=src "$TMPDIR/venv/bin/python" -m clipnest --db-path ./clipnest.sqlite3
```

上面的命令通过 `python -m clipnest` 启动服务，默认监听 `127.0.0.1:8000`。可用 `--host` 和 `--port` 更改监听地址和端口，`--reload` 用于开发时监视文件变化并自动重启。保持运行服务的终端打开，然后在本机浏览器访问 <http://127.0.0.1:8000>。查看命令行选项可在启动命令末尾添加 `--help`。默认数据库写入启动目录中的 `clipnest.sqlite3`，也可通过 `--db-path /path/to/clipnest.sqlite3` 或环境变量 `CLIPNEST_DB_PATH` 指定其他路径。剪藏、截图及其识别文字、网页正文快照和填空模板都保存在该数据库中，迁移或备份时请一并保留数据库文件。

停止服务时，在运行 ClipNest 的终端按 `Ctrl+C`。之后再次启动时，在项目根目录重复运行上面的启动命令即可。

## 备份与恢复本机数据

剪藏、截图及其识别文字、网页正文快照、摘录和填空模板等保存在 SQLite 数据库文件中。备份前先在运行服务的终端按 `Ctrl+C` 停止 ClipNest，再复制数据库文件。使用默认路径时，在项目根目录运行：

```sh
cp ./clipnest.sqlite3 ./clipnest-backup.sqlite3
```

如果启动时使用了 `--db-path` 或设置了 `CLIPNEST_DB_PATH`，请复制对应路径的数据库文件。将备份文件保存到其他安全位置；再次备份时可使用新的文件名，避免覆盖之前的副本。

恢复时先停止 ClipNest，并在项目根目录保留当前数据库副本，再将备份复制到启动时使用的数据库路径：

```sh
cp ./clipnest.sqlite3 ./clipnest-before-restore.sqlite3
cp /path/to/clipnest-backup.sqlite3 ./clipnest.sqlite3
```

将 `/path/to/clipnest-backup.sqlite3` 替换为备份文件的实际位置。若数据库使用自定义路径，第二条命令的目标也应替换为该路径。然后按原来的启动命令启动 ClipNest，应用会读取恢复后的数据库。

跨设备迁移代码片段库时，可在“设置”页导出 JSON 或 ZIP 并导入另一份 ClipNest，保留全部代码片段及其收藏状态。网页、图片、文字剪藏、快照和模板等其他数据需按前述步骤备份并恢复整个 SQLite 数据库。

以下示例创建独立的 Python 虚拟环境，并把代码片段库文件导入到新的 `clipnest-restored.sqlite3` 数据库，避免覆盖已有数据库。在项目根目录运行：

```sh
export TMPDIR="${TMPDIR:-/tmp}"
restore_venv="$(mktemp -d "$TMPDIR/clipnest-bundle-restore.XXXXXX")"
python3 -m venv "$restore_venv"
PIP_CACHE_DIR="$TMPDIR/pip-cache" "$restore_venv/bin/python" -m pip install -r requirements.txt
export PYTHONPATH=src
export PATH="$restore_venv/bin:$PATH"
python -m clipnest --db-path ./clipnest-restored.sqlite3
```

服务启动后打开 <http://127.0.0.1:8000>，进入“设置”页的“导入收藏合集”区域，选择代码片段库 `.zip` 或 `.json` 文件。点击“预览导入内容”查看新增、重复、冲突和不支持项目的数量及条目状态，再点击“确认导入”写入当前启动命令指定的数据库。要导入已有数据库，请将 `--db-path` 改为该数据库的实际路径；导入前可先按前面的步骤备份该文件。完成后在列表中搜索或打开导入的剪藏。停止服务可在运行服务的终端按 `Ctrl+C`。

安装应用依赖后，也可在项目根目录运行恢复烟测。脚本会在临时目录创建源库和目标库，启动真实 ClipNest 服务，检查 ZIP 导出、预览和确认导入、字段恢复、搜索，以及重复导入时不新增记录：

```sh
python scripts/smoke_bundle_restore.py
```

成功时会输出“ZIP 合集恢复冒烟检查通过”。

### 安装本地截图识别依赖

截图文字识别使用本机的 Tesseract OCR，不会把图片发送到外部服务。Debian 或 Ubuntu 用户可运行以下命令安装程序、简体中文和英文语言包：

```sh
sudo apt update
sudo apt install tesseract-ocr tesseract-ocr-chi-sim tesseract-ocr-eng
```

确认 Tesseract 和所需语言包均已安装：

```sh
tesseract --version
tesseract --list-langs
```

语言列表中应包含 `chi_sim` 和 `eng`。安装完成后启动 ClipNest 即可识别截图。若系统提示缺少程序或语言包，请按提示安装后重试。其他发行版可使用其软件包管理器安装 Tesseract 及 `chi_sim`、`eng` 语言数据。

## 快速剪藏

打开 <http://127.0.0.1:8000/quick-capture>，粘贴网页网址或输入一段纯文本。网页网址会自动读取可访问页面的标题和来源信息，并显示保存预览；填写备注后点击保存，内容会进入收件箱。纯文本会作为文字剪藏保存，也会进入收件箱。也可以从应用导航进入快速剪藏页。

## 通过 API 批量添加网址

服务启动后，可向 `POST /api/clips/bulk` 一次提交多个网址。复制下面的命令到终端即可测试：

```sh
curl -sS -X POST http://127.0.0.1:8000/api/clips/bulk \
  -H 'Content-Type: application/json' \
  -d '{"items":[{"url":"https://example.test/a","title":"示例页面 A"},{"url":"https://example.test/b"}]}'
```

请求中的每个 `items` 条目都需要 `url`，`title` 为可选标题。响应的 `results` 会逐项返回 `created`、`duplicate` 或 `invalid` 状态，并包含对应的 `clip` 或 `error`；顶层的 `created_count`、`duplicate_count` 和 `invalid_count` 分别汇总新建、重复和无效网址数量。

## 比较两条文字收藏

从导航栏打开“文字对比”，在左右选择框中各选一条收藏；也可以在文字收藏卡片点击“开始对比”，或从文字详情点击“加入文字对比”，再选择另一侧。选择框载入的文字可直接编辑或替换为临时粘贴内容；这些修改只用于当前对比，不会写回收藏。对比页会并排显示两侧原文，并突出标出新增行、删除行和行内文字变化；用“上一处改动”和“下一处改动”依次检查每个差异。打开“忽略空白差异”后，只有空格、制表符或换行变化的内容不会作为差异显示。

例如，检查邮件草稿的措辞和新加的一行：

```text
原文：
您好，周三前请确认演示稿。
我会把修改版发给您。

新稿：
您好，周四前请确认演示稿。
我已把修改版发给您。
另外附上测试结果。
```

对比会定位“周三”改为“周四”的行内变化、“我会”改为“我已”的变化，以及新加的测试结果行。代码片段也可以按同样方式检查：

```python
# 原文
def greeting(name):
    return f"你好，{name}！"

# 新稿
def greeting(name):
    return f"您好，{name}！"

def ready():
    return True
```

“复制左侧原文”和“复制右侧原文”会分别复制该侧完整文字，不包含对比标记；查看差异不会修改或保存回原收藏。

## 收藏截图并识别文字

1. 在首页的截图上传区域点击“选择图片”，选取 PNG、JPEG、WebP、GIF、BMP 或 TIFF 文件，再点击“保存截图”。图片原件会保存在本机数据库中，保存后会打开这张截图的详情。
2. 在详情的“截图与识别文字”区域点击“识别文字”。ClipNest 调用本机 Tesseract，并使用 `chi_sim+eng` 识别简体中文和英文；原始识别结果显示在只读文本框中，供核对和修订。
3. 在“修订文字（保存后可搜索）”文本框中输入或修正文字，再点击“保存修订”。只有保存后的修订文字会参与图片文字搜索；原始识别结果单独保留，不会自动加入搜索。点击“复制修订文字”可复制已保存的修订文字。
4. 回到首页，在“搜索剪藏”框中输入已保存修订文字里的中文词或英文错误码。搜索结果会显示截图原图和修订文字摘要；打开结果可继续查看和修改识别文本。

重启 ClipNest 后，原图、原始识别结果和修订文本都会保留。若尚未安装 Tesseract 或缺少 `chi_sim`、`eng` 语言包，详情会显示对应的安装说明；安装依赖后重新点击“识别文字”即可。OCR 完全在本机运行，不需要云端识别账号，也不会上传图片。保存截图本身不要求安装 Tesseract。

## 安装浏览器扩展并保存网页正文

ClipNest 提供适用于 Chrome 和 Chromium 系浏览器的本地扩展。先启动 ClipNest，再按以下步骤加载扩展：

1. 在 Chrome 地址栏打开 `chrome://extensions`，启用“开发者模式”。
2. 点击“加载已解压的扩展程序”，选择仓库中的 `src/clipnest/browser_extension/` 文件夹。
3. 在浏览器工具栏固定 ClipNest 扩展图标。扩展默认连接 `http://127.0.0.1:8000`，如应用运行在其他地址，请在扩展中的“ClipNest 地址”栏修改。
4. 点击“连接”读取收藏集。若浏览器提示扩展请求访问该 ClipNest 地址，请允许访问。
5. 打开普通网页并点击扩展图标。扩展会提取当前网页标题、网址和可读正文，显示在“网页正文”文本框中；检查或编辑正文、填写标签并选择收藏集后，点击“保存网页”。
6. 保存成功后，点击“在收藏库中查看”即可打开刚保存的剪藏详情。

扩展会从当前页面的 `article` 或 `main` 区域提取可读正文，优先使用文本最长的区域；未找到这些区域时读取页面正文。正文会和标题、网址一起保存为剪藏内容，可在剪藏列表和详情中查看，也可通过首页搜索查找。若当前页面无法自动提取正文，可在文本框中手动补充。剪藏会进入待整理收件箱，并加入所选收藏集。扩展直接把内容保存到 ClipNest 服务，因此使用时应用必须保持运行，浏览器也需要能够访问该服务。扩展不会读取剪贴板。浏览器内置页面和应用商店页面无法剪藏。

保存后可从扩展的成功提示打开剪藏详情，也可回到 ClipNest 首页，在搜索框按标题、网址或网页正文查找。打开剪藏详情或待整理收件箱后，可以继续修改标题、标签、备注和收藏集。

## 安装浏览器书签按钮

1. 启动 ClipNest，并在浏览器中打开本机 ClipNest 页面。
2. 进入“设置”，将“保存到 ClipNest”按钮拖到浏览器书签栏。若书签栏未显示，请先在浏览器菜单中启用书签栏。
3. 浏览网页时点击书签栏中的“保存到 ClipNest”。书签脚本会优先读取文本最长的 `article` 或 `main` 区域；如果页面没有这些区域，则读取页面正文。
4. 在打开的快速保存页检查或编辑标题、网址和网页正文，按需填写标签与备注、选择收藏集，再提交。剪藏会进入收件箱，也会同时加入所选收藏集。

书签按钮通过表单将当前页面标题、网址和可读正文发送给本机 ClipNest，不会读取剪贴板，也不会把正文放进地址栏。捕获内容会保存到现有收藏库，可在列表卡片和详情中查看，并能按正文搜索。浏览器必须能够访问 ClipNest 当前使用的本机地址，且 ClipNest 服务需要保持运行。浏览器可能因书签栏隐藏、隐私模式或组织策略而限制书签脚本，也可能禁止在特定内置页面、扩展页面或浏览器商店页面运行。部分网页会限制打开新标签页；如未出现快速保存页，请检查浏览器的弹窗设置并再次点击书签按钮。

## 导入浏览器书签与恢复书签 JSON

ClipNest 接收 Netscape Bookmark HTML 格式的浏览器书签文件。Chrome 和 Firefox 的“导出书签”功能都会生成这种 HTML 文件，扩展名通常是 `.html` 或 `.htm`。也可以导入其他工具生成的 Netscape 书签 HTML，只要文件包含标准的 `<A HREF="...">` 书签链接和可选的 `<H3>` 文件夹。ClipNest 不要求连接浏览器账号，也不会打开书签网址或抓取网页正文。

仓库中的脱敏文件 [`examples/bookmark_import_preview/bookmarks.html`](examples/bookmark_import_preview/bookmarks.html) 包含 6 条有效书签，可验证库内已有网址、文件内重复网址，以及查询参数、协议和片段不同的网址。按[样例说明](examples/bookmark_import_preview/README.md)预先保存其中的指南后，预览应显示 **4 条新增、1 条库内已有、1 条文件内重复**。HTML 和 ClipNest 导出的书签 JSON 都可以从网页界面或 API 导入，但只有 JSON 恢复支持更新已有收藏。

### 从设置页预览并导入 HTML

1. 在浏览器的书签管理器中选择“导出书签”，保存 `.html` 或 `.htm` 文件；也可直接使用仓库中的脱敏样例。
2. 启动 ClipNest，打开“设置”页的“导入浏览器书签”区域，选择 HTML 文件。选择文件和预览都不会写入数据库。
3. 选择文件夹处理方式。“标签”会把完整文件夹路径（例如“父文件夹 / 子文件夹”）写成一个标签；“收藏集”会在确认导入时按完整路径创建或复用同名收藏集。预览中可核对每条新书签的目标文件夹。
4. 点击“预览书签”，先核对新增、库内已有、文件内重复及无效项目数量，再展开明细查看标题、完整网址和文件夹路径。库内已有项与文件内重复项分别标注，不会混成可导入的新书签。
5. 对库内已有项，可点击“打开已有收藏”查看本机原收藏，核对原有标题、备注和收藏集归属；这不是访问书签的来源网页，也不会用导入文件覆盖原收藏。
6. 不打算导入时点击“取消预览”。选择文件、预览、展开明细、打开已有收藏和取消预览均不会新增收藏、修改原收藏或创建收藏集。
7. 确认内容无误后点击“确认导入”。**HTML 导入只写入此前不存在的新网址**，同一文件中后续的相同网址会跳过；库内已有收藏的标题、备注、正文、标签和收藏集归属均保持不变。完成后可返回收藏列表检查新收藏。

重复按完整网址字符串精确比较，不移除查询参数或 `#片段`，也不合并 `http` 与 `https`。例如，`https://example.com/reading?topic=python`、`https://example.com/reading?topic=sqlite`、`http://example.com/reading?topic=python` 和 `https://example.com/reading?topic=python#notes` 是 4 个不同网址；只有完全相同的网址才会去重。无效网址包括非 `http`、非 `https`、缺少主机名、含账号密码或格式错误的地址。

### 结果统计

HTML 预览把有效书签分为新增、库内已有和文件内重复三类；无效项目另行统计。`total_count` 是有效与无效条目的总数，`valid_count` 是可解析且网址有效的条目数，`invalid_count` 是无效条目数，`duplicate_count` 是库内已有与文件内重复的合计。HTML 的 `importable_count` 只包含新网址，不包含重复项；大文件的统计覆盖全部条目。

确认响应会给出 `imported_count`、`updated_count`、`skipped_count` 和 `invalid_count`。`imported_count` 是新建剪藏数，`updated_count` 是更新已有剪藏数，HTML 导入时始终为 0；`invalid_count` 是无效网址数，`skipped_count` 包含重复项和无效条目。上述样例在预置指南后确认导入，应新增 4 条、跳过 2 条、更新 0 条；再次导入同一文件不会新增或改写收藏。

### 恢复书签 JSON

在“设置”页的同一区域选择 ClipNest 导出的书签 `.json` 文件，选择文件夹和重复项处理方式后，先预览再确认。JSON 会保留备份中的标题、网址、标签和备注；“标签”模式会再添加文件夹名标签，“收藏集”模式会把文件夹名用于收藏集并保留备份标签。

JSON 恢复继续支持两种重复模式：“跳过”（`skip`）不改写已有网址；“更新”（`update`）保留已有剪藏的 ID 和正文，使用备份条目的标题、备注和标签更新它，并按所选文件夹模式补充归属，原有收藏集归属会保留。同一文件中重复网址使用更新模式时，最后处理的条目决定标题、备注和标签。JSON 的 `importable_count` 在跳过模式下扣除重复项，在更新模式下等于有效条目数。**这些更新规则只适用于 JSON 恢复，不适用于 HTML 书签导入。**

书签 JSON 的顶层是 `folders` 数组；每个文件夹包含字符串 `name` 和 `bookmarks` 数组，每条书签包含字符串 `title`、`url`，以及可选的字符串数组 `tags` 和字符串 `notes`。例如，API 请求中的 JSON 备份部分可采用以下形式：

```json
{
  "json_backup": {
    "folders": [
      {
        "name": "阅读",
        "bookmarks": [
          {
            "title": "示例文档",
            "url": "https://example.test/guide",
            "tags": ["参考"],
            "notes": "稍后阅读"
          }
        ]
      }
    ]
  },
  "folder_mode": "tags",
  "duplicate_mode": "skip"
}
```

### 通过 API 导入 JSON

`POST /api/bookmark-import/preview` 和 `POST /api/bookmark-import/confirm` 接受相同的 JSON 请求体。将上面的完整请求体保存为 `bookmark-import-request.json` 后，先预览：

```sh
curl -sS -X POST http://127.0.0.1:8000/api/bookmark-import/preview \
  -H 'Content-Type: application/json' \
  --data-binary @bookmark-import-request.json
```

预览响应包含 `valid_count`、`invalid_count`、`total_count`、`importable_count` 和 `duplicate_count`；`duplicate_mode` 为 `skip` 时，可导入数会扣除重复项，为 `update` 时有效项都可导入。检查响应后，再向确认接口提交同一请求体：

```sh
curl -sS -X POST http://127.0.0.1:8000/api/bookmark-import/confirm \
  -H 'Content-Type: application/json' \
  --data-binary @bookmark-import-request.json
```

确认响应包含 `imported_count`、`updated_count`、`skipped_count` 和 `invalid_count`。HTML API 请求可用 `html` 字段替代 `json_backup`，两者不能同时提供；HTML 固定跳过重复项，`duplicate_mode=update` 仅用于 JSON 恢复。导入仅接受格式有效且不含账号密码的 `http` 和 `https` 地址，不会访问书签指向的网页或抓取正文；书签 JSON 只恢复标题、网址、标签、备注和文件夹归属，不包含剪藏正文、快照或其他未写入 JSON 的数据。导入后可按标题、网址或文件夹路径标签搜索剪藏。

### 运行导入预览烟测并查看截图

安装应用依赖并准备好 Playwright Chromium 后，在项目根目录运行：

```sh
"$TMPDIR/venv/bin/python" scripts/smoke_clipnest_import_preview.py
```

脚本使用临时数据库启动真实 ClipNest 服务，在 Chromium 中操作“设置”页，检查三类计数、可展开明细、打开已有收藏、取消零写入、确认只新增 4 个不同网址，以及原有标题、备注和归属不变。按脚本输出的位置查看截图，可核对导入预览与导入后的页面；截图和临时验证数据不属于用户的正式收藏库。

已有的浏览器 HTML 导入和 JSON 恢复烟测也可分别运行：

```sh
python scripts/smoke_clipnest_bookmark_import.py
python scripts/smoke_clipnest_bookmark_json_restore.py
```

## 创建主题收藏集并浏览

在首页左侧“新建收藏集”区域输入项目或主题名称并创建收藏集。已有剪藏可在卡片的“加入收藏集”菜单中选择目标并确认，也可打开详情后在“收藏集”区域归类；原剪藏不会被复制或删除。点击左侧收藏集名称，或在“筛选剪藏”的“分类（收藏集）”下拉菜单中选择它，即可只浏览该清单中的剪藏。打开剪藏详情后点击原文链接，可在新标签页打开保存的网址。

也可通过 API 完成同一流程：`POST /api/collections` 创建收藏集，`PUT /api/collections/{collection_id}/clips/{clip_id}` 将已有剪藏加入收藏集，`GET /api/clips?collection={collection_id}` 浏览其中的剪藏。完整请求示例见 [`examples/bookmark_collections/README.md`](examples/bookmark_collections/README.md)。依赖安装并准备好 Playwright 缓存浏览器后，可运行真实浏览器烟测，验证创建剪藏与收藏集、归类、浏览和打开原链接：

```sh
python scripts/smoke_clipnest_bookmark_collections.py
```

## 搜索、筛选与归档剪藏

启动服务后打开首页，在下方“剪藏”列表中点击标题即可打开收藏详情。在“筛选剪藏”区域组合查找条件，列表会在输入或选择后自动更新，也可以点击“筛选”立即提交。

- “分类（收藏集）”下拉菜单默认显示“全部剪藏”，选择收藏集后只显示其中的剪藏，并按收藏集中的阅读顺序排列。
- “归档状态”可切换“全部状态”“未归档”或“已归档”，并可与收藏集、标签、来源域名和搜索条件组合使用。
- 通用搜索框会查找标题、网址、备注、正文、标签、来源域名、网页正文快照和已保存的修订截图文字，也会搜索代码片段的标题、代码正文和标签。搜索不区分大小写。旁边的“仅搜索代码片段正文”框则只匹配代码片段正文。
- 搜索文字或网页剪藏时，可在通用搜索框输入标题或已保存正文中的关键词，并继续组合来源域名等筛选条件。需要匹配连续词组时，用直引号（`"离线阅读"`）或弯引号（`“离线阅读”`）括住完整短语。
- “输入标签”支持从已有标签提示中选择，也可以输入标签名称。它会按完整标签匹配剪藏（不匹配标签片段），输入首尾空格会被忽略，且不区分大小写。
- “输入来源域名”支持从已有来源提示中选择，也可以输入域名，按来源网站筛选剪藏。
- 多个字段会同时生效，只有满足全部条件的剪藏会显示；列表会提示当前筛选条件和匹配的剪藏数量。点击“清除筛选”会清除条件并恢复完整列表，只改变显示范围，不会修改或删除任何剪藏。

搜索结果会标出匹配来源并高亮关键词。正文或已保存网页正文快照中有多处命中时，每处都会显示独立摘录。点击对应的“打开并定位”按钮，会打开详情并滚动到原文对应位置、高亮该处文字。标题、标签等收藏信息匹配项可点击标题打开详情。

打开详情后，在“查找正文关键词”中输入关键词或包含标点的短语，可查看命中总数并用“上一处”和“下一处”逐处浏览。展开或收起离线正文时，命中会按当前可见内容重新计算。点击“清空查找”可清除关键词和高亮。

使用详情中的“上一条”和“下一条”，可按当前筛选结果顺序连续阅读。点击“返回搜索结果”或“关闭”可回到原列表，继续使用原有筛选条件。

### 检查所选网页链接

在首页“剪藏”列表中勾选要检查的条目，或用“全选当前结果”选择当前显示的条目；切换筛选条件不会自动清除已选内容。然后在批量操作区点击“检查已选链接”。检查只针对手动选择的剪藏，不会自动修改、归档或删除收藏，也不会把网页正文写入数据库；ClipNest 会向链接发出 HTTP GET 请求，但不会保存响应正文。

结果中，HTTP 状态码为 200–399 的链接标记为“可访问”；其他 HTTP 状态码、无效或不支持的地址，以及连接失败或超时的链接标记为“失败”。连接失败、超时或无效地址没有 HTTP 状态码时，状态码列为空，并在错误信息中说明原因。若有失败项，可下载本次检查结果附带的 CSV；CSV 只列出失败链接，包含标题、网址、HTTP 状态码和错误信息，并使用带 UTF-8 BOM 的 UTF-8 编码，便于电子表格正确显示中文。下载复用刚完成的检查结果，不会为了生成 CSV 再次访问链接。

也可通过 `POST /api/clips/link-health` 检查所选剪藏。安装依赖后，在项目根目录运行以下烟测，验证 API 检查结果、失败 CSV 及检查过程不会修改收藏数据：

```sh
uv run python scripts/smoke_clipnest_link_health.py
```

经常按同一关键词或标签查找时，可在“为当前筛选命名专题”框中输入名称，点击“保存为专题”。以后在“选择专题”下拉菜单中选择名称，再点击“打开专题”即可恢复筛选并查看匹配内容。搜索主题保存实时查询条件，每次打开都会重新匹配，以后新增且符合条件的剪藏也会自动出现。下载的筛选结果书签 HTML 保留导出当时匹配的网页链接。

筛选后，可在剪藏列表操作区点击“导出筛选结果 Markdown”，按当前条件导出所有匹配剪藏，无需手动勾选。文件按列表顺序列出标题、类型、标签、创建时间和来源（有网址时保留为链接）；代码项另含语言和代码正文，其他剪藏另含已保存正文、备注及可用的图片识别文字（已修订文字优先），缺少正文时会注明。此入口不同于下文仅导出代码片段的“下载当前结果代码 Markdown”及仅导出手动勾选项的“下载已选 Markdown”。没有匹配结果时，按钮不可用，并提示“当前筛选结果为空，暂无可导出的 Markdown。”

代码片段可在保存时添加标签，之后也能编辑标签；打开详情可查看并管理这些标签。网页端可在首页“输入标签”筛选框中选择或输入标签，检索带有该标签的剪藏，包括代码片段。

安装应用依赖后即可运行来源网站筛选烟测。脚本会复用 Playwright 浏览器缓存；也可通过 `PLAYWRIGHT_BROWSERS_PATH` 指定缓存目录，或用 `PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH` 指定 Chromium 可执行文件。只有没有可用浏览器时，才运行 `python -m playwright install chromium`。烟测会验证筛选条件提示、精确域名匹配、清除筛选后恢复完整列表，以及筛选过程不会修改剪藏：

```sh
python scripts/smoke_clip_domain_filter.py
```

在项目根目录按前面的“安装与运行”完成依赖安装后，可运行保存搜索主题烟测，验收主题保存及后续匹配结果更新：

```sh
python scripts/smoke_saved_search_views.py
```

### 按项目整理代码片段

在首页左侧“新建收藏集”区域输入项目名称并创建收藏集。找到代码片段后，可在片段卡片的“加入收藏集”菜单中选择项目并确认；也可以打开详情，在“加入收藏集”区域完成归类。已有收藏集会显示在左侧列表中，点击项目名称即可只浏览该组片段；也可在“筛选剪藏”的“分类（收藏集）”下拉菜单中选择收藏集。

收藏集筛选可与通用搜索、代码正文搜索、语言、标签和归档状态同时使用，结果仅显示同时满足条件的片段。筛选后的代码预览与“复制代码”仍可照常使用；也可勾选多个结果，在合并预览中检查后复制。按组筛选、预览或复制只读取片段，不会改动其他收藏集中的内容。可运行真实页面端到端烟测验证建组、归类、组合筛选、预览、复制和组间隔离：

```sh
python scripts/smoke_snippet_collections.py
```

### 快速搜索并复制代码片段

在首页“筛选剪藏”区域的通用搜索框中输入代码片段的标题、代码正文或标签关键词，列表会自动更新；搜索不区分大小写，也可继续组合语言、标签、收藏集和归档状态等筛选条件。匹配的代码片段卡片会显示标题、语言、标签及代码预览；点击卡片上的“复制代码”即可复制完整代码，无需先打开详情。搜索和复制不会修改收藏库中的片段。没有匹配内容时，列表会明确提示“没有符合筛选条件的剪藏。请调整或清除筛选条件。”

通用搜索通过 `GET /api/clips?q=关键词` 查找片段标题、正文和标签；它也会搜索其他类型剪藏的相关内容。若只想搜索代码正文，可使用旁边的“仅搜索代码片段正文”框或 API 的 `snippet_q` 参数，详情见下节。

### 收藏常用代码片段

在首页“筛选剪藏”区域勾选“只看已收藏代码片段”，即可只查看已收藏的代码片段；取消勾选后恢复其他筛选条件对应的列表。代码片段卡片提供“收藏”或“取消收藏”按钮，星标状态保存在本地 SQLite 数据库中，重启 ClipNest 后仍会保留。收藏筛选可与通用搜索、代码正文搜索、语言、标签、收藏集和归档状态等条件同时使用，结果只显示满足全部条件的代码片段。只有代码片段可以收藏。

也可通过 API 收藏代码片段并筛选收藏列表；将示例中的 `123` 替换为剪藏编号：

```sh
curl -sS -X PATCH http://127.0.0.1:8000/api/clips/123/favorite \
  -H 'Content-Type: application/json' \
  -d '{"favorited":true}'
curl -sS 'http://127.0.0.1:8000/api/clips?favorited_only=true'
```

将请求中的 `"favorited":true` 改为 `false` 即可取消收藏。

### 实跑验证收藏浏览与重启持久化

安装应用依赖和 Playwright Chromium 后，可在项目根目录运行收藏浏览恢复烟测：

```sh
python scripts/smoke_clipnest_current_ci_recovery.py
```

脚本通过真实 `python -m clipnest` 入口创建两个代码片段，调用收藏 API 和
`favorited_only=true` 筛选，停止并重启服务后确认收藏状态仍保存在 SQLite 中；随后使用真实
Chromium 页面验证“只看已收藏代码片段”、取消收藏后列表为空，以及对应 API 请求成功。烟测会
收集 `console.error`、`pageerror` 和 HTTP 5xx，并在发现任一错误时失败。测试数据库和浏览器临时
目录均位于 `$TMPDIR`，浏览器优先复用 `PLAYWRIGHT_BROWSERS_PATH`（默认
`~/.cache/ms-playwright`）；若 Chromium 报 `Socket path too long`，请将 `TMPDIR` 设置为较短的
目录后重试。脚本只写入临时数据，不会修改默认数据库。

### 查看和恢复代码片段版本

在首页列表中找到代码片段并点击标题打开详情页。在版本历史区域可按时间查看各版本的保存时间和完整代码内容，选择一个版本即可与当前代码比较。点击“恢复此版本”会将所选内容设为当前代码；历史记录会保留，恢复后的片段仍可复制或编辑。没有历史版本时会显示空历史提示；代码内容为空时，详情和比较区域会显示空内容提示。

安装项目依赖后，可在项目根目录运行真实页面烟测，验证版本历史的查看、比较与恢复流程：

```sh
python scripts/smoke_snippet_version_history.py
```

### 搜索代码片段正文

在首页“筛选剪藏”区域的“仅搜索代码片段正文”框中输入变量名、函数名、错误信息或其他代码文字即可快速查找，输入时结果会自动更新；也可按语言和标签筛选。搜索只匹配代码正文，不会因为标题、标签或网页正文中出现关键词而命中。匹配结果会显示标题、语言、标签、代码预览和命中上下文，并标出“剪藏内容”这一匹配来源。代码预览用于快速检查；点击对应结果上的“复制代码”即可复制该片段的完整代码，无需先打开详情。打开详情也可查看完整代码。

API 可通过 `GET /api/clips` 搜索代码正文并组合语言、标签筛选。`snippet_q` 搜索代码正文全文；`language` 按语言名称精确筛选且忽略大小写；`tags` 按完整标签名称精确筛选，不匹配标签片段。可重复传入多个 `tags` 参数，也可在一个参数中用逗号分隔多个标签；多个标签及其他查询条件均按 AND 组合。下面的示例查找代码正文含 `parse_config`、语言为 Python、同时带有 `backend` 和 `utility` 标签的剪藏：

```sh
curl -sS --get 'http://127.0.0.1:8000/api/clips' \
  --data-urlencode 'snippet_q=parse_config' \
  --data-urlencode 'language=Python' \
  --data-urlencode 'tags=backend' \
  --data-urlencode 'tags=utility'
```

将两个标签参数合并为 `--data-urlencode 'tags=backend,utility'` 也会得到相同筛选结果。网页端的这些条件可与通用搜索、收藏集、归档状态和来源域名一起使用；若要查找包含空格的正文短语，可用直引号（`"load config"`）或弯引号（`“load config”`）括住。网页筛选后，点击“下载当前结果代码 Markdown”可导出当前结果中的代码片段；其他类型的剪藏不会写入导出文件。

### 按标签筛选并导出代码片段 Markdown

在首页“筛选剪藏”的“输入标签”框中输入一个标签，或用英文逗号、中文逗号分隔多个标签，再点击“筛选”。多个标签采用 AND 语义，剪藏必须同时带有全部标签；标签按完整名称匹配且不区分大小写。然后点击“下载当前结果代码 Markdown”，网页会从当前筛选结果中导出所有代码片段，并排除其他类型的剪藏；此操作不受手动勾选影响。标题、语言、标签和代码正文都会写入 Markdown。没有符合条件的代码片段时，下载按钮不可用，页面会显示筛选无结果的提示。

命令行也可按精确标签查找剪藏或导出代码片段；标签含空格时请用引号括起。在项目根目录运行以下命令：

```sh
python -m clipnest search-tag "代码片段"
python -m clipnest export-snippets "Python" --output "Python代码片段.md"
python -m clipnest search-tag "Python" "异步"
python -m clipnest export-snippets "Python" "异步" --output "异步Python代码片段.md"
```

`search-tag` 会按完整标签查找所有类型的剪藏，并显示可在网页界面打开的入口；它不是任意已选剪藏的导出命令，要打开这些入口需先启动 Web 服务。`export-snippets` 不需要启动 Web 服务，只按完整标签导出代码片段，不支持按任意 `clip_id` 导出。多标签采用 AND 语义，剪藏必须同时带有所有指定标签；标签按完整名称匹配且不区分大小写，含空格的标签要用引号括起。没有匹配项时，命令会显示中文提示并仍写出说明无匹配结果的 Markdown 文件。两条命令都默认读取当前目录下的 `clipnest.sqlite3`；如需指定其他数据库，可传入 `--db-path ./data/clipnest.sqlite3`，也可通过 `CLIPNEST_DB_PATH` 环境变量指定。

### 导出离线 HTML 代码片段合集

在项目根目录运行以下命令，按一个或多个精确标签导出代码片段；多个标签按 AND 筛选，剪藏必须同时带有全部标签：

```sh
python -m clipnest export-snippets-html "Python" "异步" --output "异步 Python 代码片段.html"
```

导出的 HTML 文件自包含，无需启动 Web 服务或联网即可打开，页面显示代码片段的标题、语言和代码，并支持复制代码。没有匹配结果时，页面会显示提示。命令默认读取当前目录下的 `clipnest.sqlite3`；如需指定数据库，可添加 `--db-path`：

```sh
python -m clipnest export-snippets-html "Python" --output "Python 代码片段.html" --db-path ./data/clipnest.sqlite3
```

### 合并复制多个代码片段

在首页筛选结果中勾选多条代码片段，页面会即时显示合并预览，并列出各片段的标题、语言和来源信息。使用“上移”或“下移”调整顺序后，点击“复制合并代码”即可一次复制全部内容。没有选择代码片段时，页面会提示先选择要合并复制的代码。此操作不会修改已保存的代码片段或其收藏状态。

### 导出已选代码片段 ZIP

在首页“筛选剪藏”列表中勾选要导出的代码片段，再点击“下载已选代码 ZIP”。已选内容会在更换标签或搜索条件后保留，可跨筛选累积；导出时只包含已选代码片段，即使同时选中了网页、文字或图片剪藏，也会忽略非代码内容。

下载的 `收藏导出.zip` 包含可阅读的 `索引.md`、便于程序处理的 `索引.json`，以及 `代码/` 目录下每条代码片段的独立 UTF-8 源码文件。源码文件名包含标题和剪藏编号，扩展名按语言标记生成；未知或未填写语言时使用 `.txt`。索引会记录标题、语言、标签、创建时间、来源和代码内容。

如果没有选择代码片段（包括只选择了其他类型的剪藏），不会生成 ZIP；页面会提示先选择代码片段再导出。

在“设置”页的“导入收藏合集”区域，可以将库中的全部代码片段导出为 JSON 或 ZIP。导出文件包含每条代码片段的稳定标识和收藏状态；ZIP 还附带可直接使用的源码文件。把文件复制到目标设备，在目标 ClipNest 的同一区域选择文件、预览后确认导入。预览会统计新增、重复、冲突和不支持的项目，并显示每条内容的状态。导入会保留标题、语言、标签、链接、备注、正文和收藏状态；相同标识与内容的重复条目会跳过，标识相同但内容或元数据不同的条目会标记为冲突并跳过，不会覆盖目标库中的已有内容。导入只处理代码片段，收藏合集中的其他类型内容会标明并跳过。导入会把代码片段加入目标服务当前使用的数据库，不会替换其中的其他数据；要迁移网页、图片、文字剪藏、快照、模板等其他资料，请按“备份与恢复本机数据”中的步骤迁移 SQLite 数据库。

可运行真实 HTTP 端到端烟测，在 `$TMPDIR` 下创建隔离数据库，验证全库 JSON 和 ZIP 导出、迁移预览与确认导入、收藏状态保留、重复跳过及冲突保护：

```sh
python scripts/smoke_snippet_library_transfer.py
```

API 可用重复的 `tags` 查询参数或逗号分隔值筛选剪藏，例如 `GET /api/clips?tags=Python&tags=异步`。多个标签采用 AND 语义，必须同时匹配。`POST /api/bundle-export/preview` 和 `/download` 在未提供剪藏编号时也接受 `tags` 筛选条件，按标签选择符合条件的代码片段；提供了 `clip_ids` 时则按显式编号导出：

```sh
curl -sS -X POST http://127.0.0.1:8000/api/bundle-export/download \
  -H 'Content-Type: application/json' \
  -d '{"tags":["Python","异步"],"format":"markdown"}' \
  -o "异步 Python 代码片段.md"
```

无匹配结果时，`GET /api/clips` 返回空列表，导出预览返回零条结果；下载接口返回 HTTP 422 和“没有找到符合所选标签的代码片段”。

可运行精简的真实服务端到端烟测，验证临时数据库中的多标签筛选、网页/API Markdown 下载、CLI 文件导出及无匹配提示：

```sh
python scripts/smoke_tagged_snippet_bundle_export.py
```

### 从 Markdown 文件导入代码片段

在 Web 界面使用“导入 Markdown 代码片段”文件选择入口，或在项目根目录运行以下命令导入含多个代码围栏的 Markdown 文件：

```sh
python -m clipnest import-markdown "代码片段.md"
python -m clipnest import-markdown "代码片段.md" --db-path ./data/clipnest.sqlite3
```

可识别的代码围栏会作为代码片段导入，Markdown 标题和代码围栏上的语言标记会保留。导入结果会显示导入数量；文件为空或没有可识别代码围栏时，会提示未识别到可导入的代码片段。命令默认使用当前目录下的 `clipnest.sqlite3`，也可用 `--db-path` 指定数据库文件。

### 实跑验证详情关键词定位

先完成上文“安装与运行”中的依赖安装，并在项目根目录运行烟测。脚本复用已有 Playwright Chromium 缓存，不会重复下载浏览器；如果缓存不在默认目录，可先设置 `PLAYWRIGHT_BROWSERS_PATH`，或用 `PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH` 指定本机已有的 Chromium 可执行文件。

```sh
export TMPDIR="${TMPDIR:-/tmp}"
"$TMPDIR/venv/bin/python" scripts/smoke_clipnest_detail_keyword_navigation.py
```

烟测会启动真实 ClipNest 服务和 Chromium，在 `$TMPDIR` 中创建隔离数据库、日志和截图，保存中文长文与代码片段，并验证详情中的关键词前后导航、多处命中高亮、无结果与清空状态、跨剪藏详情切换和收藏筛选，最后确认刷新后正文未被改写。Chromium 使用 `$TMPDIR` 内的独立短路径临时目录；烟测完成后会清理临时数据库与服务，并打印逐项通过信息和证据目录。烟测必须启用断言，不能使用 `python -O`。

验证网页剪藏标题和正文搜索、来源域名组合筛选及命中定位，可运行：

```sh
python scripts/smoke_clip_content_search.py
```

### 复制即跑：搜索、域名筛选与收藏集导出烟测

如果只需快速确认真实收藏列表的搜索、筛选和既有导出能力，可运行精简的端到端烟测：

```sh
python scripts/smoke_search_filter.py
```

脚本会在 `$TMPDIR` 下创建临时 SQLite 数据库并启动真实 ClipNest 服务，写入示例收藏后依次验证标题、网址和备注搜索、大小写与首尾空格归一、收藏集筛选、来源域名筛选、组合条件和空结果。随后请求收藏集 HTML 书签导出，检查导出顺序、内容范围和响应头，并确认整个查询与导出过程不会修改数据库。成功时会输出“搜索、筛选与收藏集 HTML 导出冒烟检查通过”。

### 复制即跑：启动并验证带空格的引号查询

先按“安装与运行”完成依赖安装，然后在项目根目录的终端运行以下命令。示例会使用临时 SQLite 数据库启动本机服务，录入一条示例剪藏，查询正文中带空格的完整短语，并在结束时停止服务、删除临时数据库。请确认本机 `8000` 端口未被占用。

```sh
export TMPDIR="${TMPDIR:-/tmp}"
export PYTHONPATH=src
export PATH="$TMPDIR/venv/bin:$PATH"
demo_dir="$(mktemp -d "$TMPDIR/clipnest-quoted-search.XXXXXX")"
db_path="$demo_dir/clipnest.sqlite3"
python -m clipnest --db-path "$db_path" &
server_pid=$!
cleanup() {
  kill "$server_pid" 2>/dev/null || true
  wait "$server_pid" 2>/dev/null || true
  rm -rf -- "$demo_dir"
}
trap cleanup EXIT
attempt=0
until curl -fsS http://127.0.0.1:8000/ >/dev/null; do
  attempt=$((attempt + 1))
  if [ "$attempt" -ge 30 ]; then
    echo "ClipNest 服务启动失败" >&2
    exit 1
  fi
  sleep 1
done
curl -fsS -X POST http://127.0.0.1:8000/api/clips \
  -H 'Content-Type: application/json' \
  -d '{"url":"https://example.test/weekend-hike","title":"周末徒步记录","content":"路线备忘：青山竹影 徒步路线，早晨八点出发。","source_type":"web"}'
printf '\n带空格的完整短语查询结果：\n'
curl -fsS --get --data-urlencode 'q="青山竹影 徒步路线"' \
  http://127.0.0.1:8000/api/clips
printf '\n'
```

查询结果应包含“周末徒步记录”及 `match_phrase` 字段。`--data-urlencode` 会正确编码空格和引号；搜索会去掉成对的直引号，并将引号内含空格的文字作为一个完整短语匹配。

网页筛选支持搜索、标签、来源域名、收藏集和归档状态；跨筛选手动累积选择并导出 Markdown 的完整说明见下方“将所选收藏导出为 Markdown”。筛选结果只提供候选，不会代替用户勾选。

需要归档整理时，勾选剪藏后点击“批量归档”可将其从待处理内容中收起；在“已归档”筛选中勾选内容并点击“取消归档”，即可恢复到未归档列表。归档状态保存在 SQLite 数据库中，重启服务后仍会保留。未选择剪藏时，页面会提示先选择条目；重复归档、重复取消归档或条目不存在时，操作结果会显示相应中文反馈及成功、失败数量。

### 实跑验证 Markdown 导出

在项目根目录运行以下命令，启动隔离的真实 ClipNest HTTP 服务和临时 SQLite 数据库，实跑验证搜索与归档筛选、空结果拒绝、文件下载及读回，并核对标题、正文、原始链接、保存时间和筛选排除项：

```sh
python scripts/smoke_clip_markdown_export.py
```

也可通过 API 筛选或批量更改归档状态：`GET /api/clips?archived=all`、`archived=unarchived` 和 `archived=archived` 分别查询全部、未归档和已归档剪藏。向 `POST /api/clips/archive` 传入剪藏 ID 列表和目标状态；将 `archived` 设为 `false` 可恢复剪藏。以下分别归档和恢复 ID 为 12 和 34 的剪藏：

```sh
curl -sS -X POST http://127.0.0.1:8000/api/clips/archive \
  -H 'Content-Type: application/json' \
  -d '{"clip_ids":[12,34],"archived":true}'
curl -sS -X POST http://127.0.0.1:8000/api/clips/archive \
  -H 'Content-Type: application/json' \
  -d '{"clip_ids":[12,34],"archived":false}'
```

响应包含逐条操作结果，以及 `success_count` 和 `failure_count`；已处于目标状态或不存在的剪藏会计为失败，不影响其他条目的处理。

## 查找相似收藏并合并重复书签

ClipNest 支持按正文查找相似片段，也会按 URL 显示重复链接候选。相似片段查找用于文字和代码剪藏，可识别正文完全重复及正文足够长、内容重合度较高的条目；短文本或少量常见词重合不会作为相似结果。该功能只提供人工核对建议，不会自动删除或合并收藏。

打开文字或代码剪藏的详情，点击“查找相似片段”，即可查看正文相同或高度相似的其他剪藏。结果显示匹配类型、标题和标签，点击结果可打开对应剪藏详情；当前剪藏会从结果中排除，没有匹配项时会显示提示。也可通过 `GET /api/clips/{clip_id}/similar` 获取指定剪藏的匹配项。

“重复链接”是另一项按 URL 分组的整理提示：只有数据库中已保存的 URL 字符串逐字相同才会进入同一组；分组时不做 URL 归一化、去除空白或大小写折叠，也不改写 fragment 或 query string。任何字符差异（包括参数顺序、fragment 或大小写）都会让网址留在不同组。组内收藏的标题、标签、备注或收藏集可以不同。

脱敏数据示例见 [`examples/duplicate_bookmarks/bookmarks.json`](examples/duplicate_bookmarks/bookmarks.json)：其中两条 URL 完全相同，另有带不同 fragment 和不同路径的非重复收藏。保存时会先去掉 URL 输入两端空白；重复分组本身则仅比较保存后的字符串，不排序查询参数、不删除 fragment，也不折叠大小写。

### 网页入口

1. 启动服务后打开 `http://127.0.0.1:8000/`，在首页剪藏列表中查看“重复链接”区域。每组显示 URL、收藏数量和条目摘要；可打开详情逐条核对标题、正文或备注、标签、收藏集和保存时间。
2. 选择要保留的收藏作为主条目，预览合并后的标签并比较不同备注，再编辑最终标题和备注。预览或取消都不会写入数据。
3. 检查无误后点击确认合并：标签合并到主条目，最终标题和备注写入主条目，组内其他收藏记录会被删除。搜索、收藏集、标签或归档筛选只影响页面展示；页面会提示当前组是否还有未显示的条目。

### API 入口

请求 `GET /api/clips/duplicates` 可直接获取全部重复 URL 分组：

```sh
curl -sS http://127.0.0.1:8000/api/clips/duplicates
```

响应包含 `groups` 和 `duplicate_count`。每个 `groups` 项包含分组 URL、`count` 以及组内完整的 `clips` 详情；`duplicate_count` 是所有重复分组中的收藏条目总数，不是分组数量。例如：

```json
{
  "duplicate_count": 2,
  "groups": [
    {
      "url": "https://example.test/article",
      "count": 2,
      "clips": [
        {"id": 12, "title": "第一条收藏", "url": "https://example.test/article"},
        {"id": 34, "title": "第二条收藏", "url": "https://example.test/article"}
      ]
    }
  ]
}
```

重复分组只作为待核对候选，不会因读取分组、打开详情或刷新页面而自动修改数据。确认后，界面通过 `POST /api/clips/duplicates/merge` 提交最终选择：

```sh
curl -sS -X POST http://127.0.0.1:8000/api/clips/duplicates/merge \
  -H 'Content-Type: application/json' \
  -d '{"url":"https://docs.example.test/guide?lang=zh","keep_id":12,"clip_ids":[12,34],"title":"ClipNest Linux 安装指南","notes":"已核对：按 Ubuntu 24.04 步骤安装。"}'
```

请求字段为分组 `url`、保留条目的 `keep_id`、待合并组内收藏 ID 列表 `clip_ids`（包含 `keep_id`），以及最终的 `title` 和 `notes`。浏览器书签 HTML 导入后，如果 `https://docs.example.test/guide?lang=zh` 出现两条收藏，一条标题为“安装指南”并带“部署”标签，另一条标题为“Linux 安装步骤”并带“Linux”标签且备注过时，可选择前者保留；预览确认标签并集后，将标题改为“ClipNest Linux 安装指南”、备注改为已核对的新步骤，再确认合并。确认会保留所选主条目并删除组内其他记录；保存 URL 任一字符不同的收藏都不会进入同一候选组。

在项目根目录运行以下命令，可使用临时数据库和真实 ClipNest 服务，实跑检查 API 分组、首页“重复链接”展示、预览、取消及确认合并：

```sh
python scripts/smoke_duplicate_bookmark_merge.py
```

若只需验证只读分组入口，可运行以下精简 HTTP 冒烟检查。它从上述示例创建收藏，检查重复组及完整条目详情，并比较 API 读取前后的 SQLite 数据库转储，确认读取不会改写收藏：

```sh
python scripts/smoke_clipnest_duplicate_bookmarks.py
```

## 批量导出书签 HTML 并导入浏览器

在首页的剪藏列表中，可点击“下载筛选结果书签 HTML”导出符合当前筛选条件的全部剪藏，不必先逐条勾选。若只想导出指定条目，请勾选剪藏后点击“下载已选书签 HTML”；“全选当前结果”会将当前筛选结果加入已选项。切换筛选条件不会清除之前的选择，如只需导出新筛选出的条目，请先点击“清空已选”。

需要完整备份时，点击“下载全部书签 HTML”导出整个收藏库；打开一个收藏集后，点击“下载收藏集及子收藏集书签 HTML”，会一并导出当前收藏集和所有下级收藏集中的书签。导出文件会保留文件夹嵌套结构。脱敏示例见 [`examples/bookmark_export/bookmarks.html`](examples/bookmark_export/bookmarks.html)。

批量导出会按剪藏所属的收藏集名称建立文件夹；同一剪藏属于多个收藏集时，会分别出现在对应文件夹中，未归入收藏集的剪藏放入“未分类”文件夹。导出不按剪藏类型筛选：只要有有效的 `http` 或 `https` 网址，就会作为书签；没有有效网址的剪藏会被省略。HTML 文件只保留书签标题、网址和文件夹结构，不包含 ClipNest 的正文、备注、标签、快照或其他收藏数据。

下载完成后，在目标浏览器的书签管理器中选择“导入书签”或“从 HTML 文件导入”，选中刚下载的 `.html` 文件并确认。Chrome、Edge、Firefox 等浏览器的菜单名称和位置可能不同；导入后，浏览器会将 HTML 中的链接加入书签，并保留导出文件中的文件夹结构。也可使用 [`examples/bookmark_export/README.md`](examples/bookmark_export/README.md) 中的脱敏文件练习导入。

也可以直接调用以下 HTML 导出 API：

- `GET /api/clips/bookmarks.html` 导出当前筛选结果，查询参数与 JSON 筛选导出相同（例如 `collection`、`tag`、`tags`、`source`、`q`、`snippet_q`、`language`、`archived` 和 `favorited_only`）。
- `GET /api/bookmarks.html?clip_ids=...` 导出手动选择的剪藏；`clip_ids` 可重复传入。
- `GET /api/collections/{collection_id}/bookmarks.html` 导出单个收藏集；可重复传入 `clip_ids`，且只接受属于该收藏集的剪藏。

响应是 UTF-8 编码的 Netscape 书签 HTML。无效网址会被省略；部分省略时，`X-ClipNest-Invalid-URL-Count` 响应头给出数量，输入全部没有有效网址时返回 HTTP 422。

无需浏览器即可运行以下 HTTP 冒烟检查，验证已选书签 HTML 导出、收藏集和“未分类”文件夹分组，以及导出不会改动 API 状态：

```sh
python scripts/smoke_clipnest_bookmark_html_export.py
```

### 导出机器可读的浏览器书签 JSON

首页提供“下载筛选结果书签 JSON”和“下载已选书签 JSON”按钮；打开收藏集后也可点击“下载书签 JSON”。这些按钮分别调用以下接口，也可直接调用 API：

- 首页“筛选剪藏”当前结果：`GET /api/clips/bookmarks.json`，筛选查询参数与 HTML 筛选导出相同。
- 首页手动勾选的剪藏：`GET /api/bookmarks.json`，为每个所选条目重复传入 `clip_ids` 查询参数；结果按收藏集名称分组。
- 单个收藏集：`GET /api/collections/{collection_id}/bookmarks.json`；可重复传入 `clip_ids`，仅导出该收藏集中指定的条目。

文件是 UTF-8 JSON，顶层为 `folders` 数组；每个文件夹包含 `name` 和 `bookmarks`，每条书签包含 `title`、`url`、`tags` 和 `notes`。首页筛选或手动选择的结果按收藏集名称分组，没有收藏集的条目放在“未分类”中；同一剪藏属于多个收藏集时会分别出现在对应文件夹。仅导出有效的 HTTP 或 HTTPS 链接，其他网址会被省略。

此格式包含书签标题、网址、标签、备注和文件夹结构，但不包含剪藏正文、ClipNest 账号凭据或服务端配置；网址会原样保留，因此若网址中带有访问令牌等敏感参数，也会出现在导出文件中。它不同于普通 ClipNest 剪藏数据合集 JSON（通过 `POST /api/bundle-export/download` 导出，包含 `收藏内容` 及其剪藏字段），也不是可直接导入浏览器的 Netscape 书签 HTML；需要浏览器原生导入时请使用上面的 HTML 导出。

## 将收藏集导出为浏览器书签

在首页打开要导出的收藏集，点击剪藏列表上方的“下载书签 HTML”，将文件保存到本机。随后在目标浏览器的书签管理器中选择“导入书签”或“从 HTML 文件导入”，选中下载的文件并确认；各浏览器的菜单名称和位置可能不同。导出的有效网页链接会放在以收藏集名称命名的文件夹中；HTML 文件只包含书签标题、网址和文件夹结构，不包含正文、备注、标签或快照。

该收藏集也可通过 `GET /api/collections/{collection_id}/bookmarks.json` 获取 JSON 书签数据；API 详情和格式边界见上文。

导出文件只包含有效的 `http` 和 `https` 网页链接，不包含没有有效网址的剪藏。如果下载提示有链接被省略，提示中的数量是未导出的书签条目数；同一剪藏属于多个收藏集时会展开为多个书签条目。若收藏集没有可导出的有效网页链接，页面会提示无法下载。

## 保存网页正文并离线阅读

1. 在首页或“快速剪藏”页输入要保存的网页地址。网页需在抓取时可访问。
2. 勾选“保存时同时抓取网页正文快照”并保存剪藏。成功提示会显示抓取到的标题和正文字符数；如果抓取失败，剪藏仍会保存，并提示快照未能保存。
3. 打开剪藏详情即可阅读已保存的标题和正文，也可通过原网页链接返回来源页面。若这条剪藏还没有快照，在详情中点击“抓取并保存网页正文”；已有快照时可点击“重新抓取正文快照”更新内容。

此处的正文快照由 ClipNest 服务在保存剪藏后重新请求网页生成；浏览器扩展则在保存剪藏时从当前打开的页面提取可读正文，直接作为剪藏内容保存。正文快照写入与剪藏相同的 SQLite 数据库，因此重启 ClipNest 后仍可打开。阅读快照时不需要原网页保持可用或设备联网；重新抓取时则需要能够访问原网页。

## 划重点、添加批注和回看摘录

先为网页剪藏保存正文快照，再从剪藏详情点击“阅读离线正文”。在阅读页选中要记住的文字，点击“添加摘录”，可填写批注后点击“保存摘录”。在“本篇摘录”列表中可删除不再需要的摘录。

剪藏详情和收藏集视图会汇总摘录及其批注。点击摘录可打开对应剪藏的离线正文并跳到原文位置。摘录和正文快照保存在本机 SQLite 数据库中，重启 ClipNest 后仍可回看。

## 复制引用摘录

打开网页剪藏详情，选中正文中的一段文字并点击“复制选中内容为引用”，再粘贴到笔记。例如，在《项目复盘》详情中选中“先记录结论，再补充上下文。”，复制后粘贴到会议笔记，引用会带上剪藏标题和原文链接；没有来源时显示“未记录来源”。若浏览器拒绝剪贴板写入，可使用页面提供的手动复制入口选中引用，再按 `Ctrl+C`（macOS 按 `Cmd+C`）。安装应用依赖和 Playwright Chromium 后，可从项目根目录运行此烟测：

```sh
python scripts/smoke_clipnest_quote_copy.py --launch
```

## 将所选收藏导出为 Markdown

在首页“筛选剪藏”区域，勾选剪藏卡片上的复选框，或点击“全选当前结果”。搜索、标签、来源域名、收藏集或归档筛选改变后，已选内容会保留，可跨搜索结果、标签、来源域名和收藏集累积选择。列表下方的“已选剪藏与导出顺序”会显示全部已选内容，可用“上移”或“下移”调整导出顺序。此手动多选导出适用于网页、链接、文字、图片等普通剪藏，不是仅导出代码片段。

点击“下载已选 Markdown”可直接下载 `.md` 文件；也可点击“预览导出”，检查条目、数量和文件名后选择 Markdown 再下载。导出按当前顺序逐条列出标题、类型、标签、创建时间和来源；可用的来源链接会保留原始网址作为链接目标。标题、标签和链接文字等 Markdown 文本字段中的特殊字符会转义，已保存正文和备注则按保存内容原样写入。预览导出也提供 JSON 和 ZIP 选项。

### 导出所选收藏为 JSON

勾选要导出的剪藏后，点击“预览导出”，在格式菜单中选择“JSON（.json）”，确认文件名为 `收藏导出.json` 后点击“下载所选内容”。JSON 只包含本次选择的内容，不会自动导出整个收藏库；要迁移全部代码片段，请使用“设置”页的“导出全部代码片段（JSON）”。浏览器书签的导入与导出仍使用 HTML 文件，此处 JSON 是 ClipNest 剪藏数据导出格式。

文件是 UTF-8 JSON 对象，顶层 `收藏内容` 数组中的每条记录包含 `id`、`类型`、`标题`、`标签`、`创建时间`、`来源`、`bundle_id`、`链接`、`正文`、`备注`、`favorited`、`图片文字`、`原图文件`、`图片类型`、`语言` 和 `代码文件` 字段。图片文字优先使用已修订的识别结果，否则使用原始识别结果；图片二进制不会嵌入 JSON，`原图文件` 和 `代码文件` 是文件名引用，代码正文保存在 `正文` 字段中。

导出只读取本机已保存的数据，不重新抓取网页、不重新 OCR 图片，也不修改数据库。网页或链接没有已保存正文时会如实注明；已保存的备注单独标为备注，不会冒充正文。图片收藏优先使用当前已保存的修订文字，没有修订文字时则明确标注“原始识别结果”；不会补写或扩写其他未保存的文字。没有选中收藏时，页面显示“已选 0 条，请先勾选要导出的剪藏。更换筛选后已选内容会保留，可跨标签与搜索结果累积。”，下载按钮保持禁用且不发请求。

对应 API 为 `POST /api/bundle-export/preview` 和 `POST /api/bundle-export/download`。请求 JSON 示例为 `{"clip_ids":[12,34],"format":"markdown"}`；普通 JSON 导出将 `format` 设为 `json`，也可在请求中传入 `template_ids`。接口按请求中各 ID 列表的首次出现顺序处理并去重，不修改数据库。先通过 `GET /api/clips` 配合 `q`、`tag`、`source`、`collection`、`archived` 等参数筛选候选，再传入用户实际选中的编号；筛选不会代替用户选择。Markdown 下载为 UTF-8 `text/markdown`，JSON 下载为 UTF-8 `application/json`，文件名分别为 `收藏导出.md` 和 `收藏导出.json`。下载接口在没有可导出的 ID 时返回 HTTP 422，详情为“请至少选择一条收藏内容”，不会生成空文件。

### 实跑验证所选收藏导出

在项目根目录运行以下命令，启动隔离的 ClipNest 服务和临时数据库，并通过真实浏览器依次创建、勾选和调整剪藏顺序，实跑验证下载文件中的顺序、正文、来源链接、未选条目排除及空选择提示：

```sh
python scripts/smoke_clipnest_markdown_export.py
```

## 整理收件箱

点击首页的待整理数量或导航栏中的“待整理”，即可补充或修改标题、多个标签和备注，并选择要归入的收藏集；多个标签用逗号分隔。剪藏详情也可查看和编辑标签。保存修改后标签会保留在本机数据库中，重启 ClipNest 后仍可查找和筛选。点击“完成并整理下一条”保存修改并继续处理。收藏集可以从导航栏打开和管理，搜索框支持查找标题、链接、内容、标签和来源域名。

在首页“筛选剪藏”区域，可在“输入标签”框中选择已有标签提示或输入标签，再按需填写搜索词和来源域名，点击“筛选”组合条件查找剪藏；点击“清除筛选”可恢复完整列表。

在搜索框中用直引号（`"离线阅读"`）或弯引号（`“离线阅读”`）括住文字，即可搜索完整短语。结果会标出匹配来源，并在摘要中高亮短语。正文或已保存网页正文快照中有多处命中时，搜索结果会分别显示各处摘录；点击要查看的摘录即可打开剪藏详情并跳到原文对应位置。详情页提供返回搜索结果的入口，可回到原搜索列表继续查看其他命中。只命中标题、标签等收藏信息，或没有已保存正文时，可点击“打开剪藏”；详情会说明无法定位原文。

## 保存和使用填空模板

填空模板适合保存需要反复发送、但其中部分内容会变化的文字，例如版本发布通知、客户回复、值班交接或会议纪要。模板正文使用 `{{字段名}}` 标记待填写内容：字段名可以包含空格，前后空白会被忽略；同名字段在正文中出现多次时只会生成一个输入框，填写一次即可全部替换。

### 完整示例：版本发布通知

在“填空模板”中创建一个名为“版本发布通知”的模板，正文可以直接复制下面的内容：

```text
主题：{{项目名}} {{版本号}} 发布通知

大家好：

{{项目名}} {{版本号}} 已于 {{发布日期}} 发布。
本次重点更新：
- {{更新一}}
- {{更新二}}

如有问题，请在 {{反馈渠道}} 联系 {{负责人}}。
感谢大家配合。
```

打开模板后，为各字段填写例如下面的内容：

| 字段 | 示例值 |
| --- | --- |
| 项目名 | ClipNest |
| 版本号 | v1.2.0 |
| 发布日期 | 2026 年 12 月 18 日 |
| 更新一 | 增加填空模板，可快速生成重复通知 |
| 更新二 | 支持将生成文字另存为普通剪藏 |
| 反馈渠道 | #clipnest-support |
| 负责人 | 林宁 |

填写完成后，预览结果会变成：

```text
主题：ClipNest v1.2.0 发布通知

大家好：

ClipNest v1.2.0 已于 2026 年 12 月 18 日发布。
本次重点更新：
- 增加填空模板，可快速生成重复通知
- 支持将生成文字另存为普通剪藏

如有问题，请在 #clipnest-support 联系 林宁。
感谢大家配合。
```

### 操作步骤

1. 按上面的“安装与运行”示例启动 ClipNest，并在浏览器打开 <http://127.0.0.1:8000>。
2. 在左侧导航点击“填空模板”，再点击“新建模板”。如果已有文字或代码片段剪藏，也可以在剪藏详情点击“转为填空模板”，这会创建一份模板副本。
3. 填写“模板名称”和“模板正文”，在需要变化的位置写入 `{{字段名}}`，然后点击“保存模板”。
4. 在模板列表中点击“打开并填写”，为每个不同字段填写值。同名字段只需填写一次；例如正文中出现两次 `{{项目名}}`，只会有一个“项目名”输入框。
5. 输入字段时，下方“生成预览”区域会实时替换并显示完整文字。尚未填写的字段会在状态提示中列出，预览中的对应位置暂为空；全部字段填写完成后，复制和保存按钮才会启用。
6. 确认预览无误后点击“复制生成文字”，即可粘贴到邮件、工单或聊天工具中。
7. 如需在 ClipNest 中留档，可选择“保存生成结果到收藏集（可选）”，再点击“保存生成结果”。生成内容会另存为普通文字剪藏，之后可以搜索、加标签、收藏或加入收藏集。

保存生成结果不会覆盖模板正文；从剪藏转换也不会改写或删除原剪藏。模板、填写后的普通文字剪藏和其他数据都保存在本机 SQLite 数据库中，重启应用后仍可在“填空模板”页面搜索、打开和继续使用。模板正文没有字段时也可以直接预览、复制或保存为普通文字剪藏。

## 整理主题合集并导出 HTML

主题阅读页可以将相关的文字、链接和图片剪藏编成一份可连续阅读的清单。先在首页左侧“新建收藏集”处创建收藏集，再从首页剪藏卡片或剪藏详情的“收藏集”区域选择目标收藏集，点击“加入收藏集”。加入收藏集不会移除或删除原剪藏。首页打开某个收藏集后，可在剪藏卡片上点击“上移”或“下移”调整顺序，也可点击“移出收藏集”；详情页的“收藏集”区域也可以移出剪藏。

打开导航栏的“主题阅读页”（`/topics`），点击“新建主题页”，填写主题标题和简介，选择来源收藏集，再勾选要加入清单的剪藏。用阅读顺序列表中的上移、下移按钮编排条目，也可以移除不需要的条目；这不会删除收藏集中的原剪藏。点击“创建主题页”保存后，可在页面中打开阅读页检查标题、简介和内容顺序。后续可在“主题阅读页”列表中编辑主题页，或删除整份主题页。

在阅读页点击“下载独立 HTML”即可导出网页文件。下载完成后打开 `.html` 文件即可阅读，适合本机归档或通过文件方式分享。阅读页也提供 `/read/{share_id}` 格式的本地分享链接，例如服务地址为 `http://127.0.0.1:8000` 时，链接为 `http://127.0.0.1:8000/read/{share_id}`。本地分享链接需要读者能够访问 ClipNest 服务，且服务保持运行；下载的 HTML 文件可独立打开。合集数据保存在本机 SQLite 数据库中，导出的 HTML 是单独文件。

删除主题页后，对应的本地分享链接会失效；原剪藏仍保留在收藏库中。

## 将收藏集导出为可分享的 Markdown 文档

在首页导航栏中选择要导出的收藏集，打开该收藏集后，在剪藏列表的操作区点击 Markdown 导出按钮，即可将文档下载到浏览器。导出的 Markdown 按收藏集顺序包含每条剪藏的标题、已保存正文和标签，可直接阅读或作为文件分享。这是按收藏集顺序导出的专属功能，与跨搜索、标签或来源域名筛选后手动多选的 Markdown 导出不同，不需要跨筛选累积勾选。若收藏集为空，页面会提示当前没有可导出的剪藏，并建议先添加剪藏。

导出只读取收藏集中的剪藏并生成下载文件，不会修改、移出或删除收藏集及原剪藏。

## 导出 EPUB 离线阅读

ClipNest 可以把单条剪藏、收藏集或主题阅读页打包成 EPUB 电子书。书中包含剪藏标题、摘要、正文和可点击的原文链接，并提供可在电子书阅读器中浏览的目录。导出文件会直接下载到浏览器默认下载目录；将 `.epub` 文件传入支持 EPUB 的阅读器后即可离线阅读。

单条剪藏：打开剪藏详情，在对话框中点击“下载 EPUB”。收藏集：在首页选中收藏集，在剪藏列表右侧点击“下载 EPUB”。主题阅读页：在 `/topics` 打开已有主题页的阅读页，再点击标题下方的“下载 EPUB”；书中剪藏会遵循主题页编排的顺序。空收藏集或没有剪藏的主题页会显示简体中文提示，说明当前没有可导出的剪藏并建议先添加剪藏。

导出由本机 ClipNest 服务生成，不会把文件上传到外部服务。若剪藏有已保存的网页正文快照，EPUB 会优先使用完整快照；没有快照时使用剪藏已保存的文字内容。若两者都没有正文，章节会显示“暂无正文内容”，但标题、已有摘要和有效的原文链接仍会保留。

## 开发检查

应用需要 Python 3.11 或更高版本。CI 使用 Python 3.12，并在 Ubuntu 中安装 Tesseract、简体中文和英文语言包、Noto CJK 字体及虚拟显示依赖。`requirements.txt` 是应用运行依赖；测试还需要 Pillow、httpx、pytest 和 ruff。

### Ruff 静态检查

在已安装开发依赖的虚拟环境中，从仓库根目录运行与 CI 等价的检查命令：

```sh
python -m ruff check .
```

仓库根目录的 `ruff.toml` 当前启用 E4、E7、E9 和 F 规则。若只需复查改动文件，可以把 `.` 换成文件或目录路径。若出现 `No module named ruff`，请在运行检查的同一 Python 环境中执行 `python -m pip install ruff`。检查结果与 CI 不一致时，确认命令是在仓库根目录运行，并核对输出中的文件、行号和规则编号。

### CI 状态与失败诊断

仓库采用 `src` 布局。CI 从仓库根目录执行 `python -m pytest -q`，由 `pytest.ini` 中的 `pythonpath = src` 提供 `clipnest` 的导入路径。排查失败时，先确认运行对应的提交 SHA，再查看该运行的完整日志；不要将其他提交上的失败归因到当前代码。登录 GitHub CLI 后，可用 `gh run view <运行编号> --log` 查看日志，并从 Ruff 输出记录文件名、行号和规则，再按 `ruff.toml` 修复代码。工作流在全部检查通过后打印 `CI_GREEN head_sha=<完整提交 SHA>`。

### 冷启动并复跑 CI

以下命令按 `.github/workflows/ci.yml` 的检查顺序复跑 CI，适用于 Ubuntu，请在仓库根目录执行。Python 虚拟环境与依赖缓存位于临时目录；Playwright 使用 `PLAYWRIGHT_BROWSERS_PATH` 指定的浏览器缓存。只有没有可用浏览器缓存或可执行文件时才安装 Chromium。烟测脚本也支持通过 `PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH` 指定浏览器可执行文件。

```sh
sudo apt-get update
sudo apt-get install --yes tesseract-ocr tesseract-ocr-chi-sim tesseract-ocr-eng fonts-noto-cjk xvfb
export TMPDIR="${TMPDIR:-/tmp}"
export CLIPNEST_CI_DIR="$(mktemp -d "$TMPDIR/clipnest-ci.XXXXXX")"
export PIP_CACHE_DIR="$CLIPNEST_CI_DIR/pip-cache"
export PLAYWRIGHT_BROWSERS_PATH="${PLAYWRIGHT_BROWSERS_PATH:-$HOME/.cache/ms-playwright}"
python3.12 -m venv "$CLIPNEST_CI_DIR/venv"
"$CLIPNEST_CI_DIR/venv/bin/python" -m pip install -r requirements.txt Pillow httpx pytest ruff
```

仅在没有可用 Chromium 缓存或指定的可执行文件时运行：

```sh
"$CLIPNEST_CI_DIR/venv/bin/python" -m playwright install --with-deps chromium
```

准备好浏览器后，继续运行静态检查、密钥样式检查和全部 9 项 CI 烟测：

```sh
"$CLIPNEST_CI_DIR/venv/bin/python" -m compileall -q src scripts
"$CLIPNEST_CI_DIR/venv/bin/python" -m pytest -q
"$CLIPNEST_CI_DIR/venv/bin/python" -m ruff check .
if git grep -nEI 'BEGIN (RSA|OPENSSH|EC|DSA) PRIVATE KEY|gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}|sk-[A-Za-z0-9]{20,}' -- .; then
  echo "发现疑似密钥，请先移除或脱敏。" >&2
  exit 1
fi
"$CLIPNEST_CI_DIR/venv/bin/python" scripts/smoke_clipnest_bookmark_json_export.py
"$CLIPNEST_CI_DIR/venv/bin/python" scripts/smoke_clipnest_bookmark_html_export.py
"$CLIPNEST_CI_DIR/venv/bin/python" scripts/smoke_clipnest_bookmark_export.py
"$CLIPNEST_CI_DIR/venv/bin/python" scripts/smoke_clipnest_bookmark_json_restore.py
"$CLIPNEST_CI_DIR/venv/bin/python" scripts/smoke_clipnest_bookmark_import.py
"$CLIPNEST_CI_DIR/venv/bin/python" scripts/smoke_filtered_bookmark_export.py
"$CLIPNEST_CI_DIR/venv/bin/python" scripts/smoke_clipnest_bookmark_collections.py
"$CLIPNEST_CI_DIR/venv/bin/python" scripts/smoke_clipnest_link_health.py
"$CLIPNEST_CI_DIR/venv/bin/python" scripts/smoke_clipnest_import_preview.py --output-dir "$CLIPNEST_CI_DIR/bookmark-import-preview"
```

CI 使用的系统依赖为 `tesseract-ocr`、`tesseract-ocr-chi-sim`、`tesseract-ocr-eng`、`fonts-noto-cjk` 和 `xvfb`。本机已有 Chromium 时，可将 `PLAYWRIGHT_BROWSERS_PATH` 指向 Playwright 浏览器缓存目录；也可用 `PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH` 指定浏览器可执行文件。

以下片段相关烟测是工作流之外的可选扩展检查，可按需运行：

```sh
"$CLIPNEST_CI_DIR/venv/bin/python" scripts/smoke_code_snippet_preview.py
"$CLIPNEST_CI_DIR/venv/bin/python" scripts/smoke_snippet_tag_search.py
"$CLIPNEST_CI_DIR/venv/bin/python" scripts/smoke_snippet_content_search.py
"$CLIPNEST_CI_DIR/venv/bin/python" scripts/smoke_snippet_quick_search.py
"$CLIPNEST_CI_DIR/venv/bin/python" scripts/smoke_snippet_batch_copy.py
"$CLIPNEST_CI_DIR/venv/bin/python" scripts/smoke_snippet_library_transfer.py
"$CLIPNEST_CI_DIR/venv/bin/python" scripts/smoke_snippet_collections.py
"$CLIPNEST_CI_DIR/venv/bin/python" scripts/smoke_collection_markdown_export.py
"$CLIPNEST_CI_DIR/venv/bin/python" scripts/smoke_snippet_version_history.py
"$CLIPNEST_CI_DIR/venv/bin/python" scripts/smoke_similar_snippets.py
"$CLIPNEST_CI_DIR/venv/bin/python" scripts/smoke_snippet_variables.py
```

### 相似片段查找烟测

在安装应用依赖和 Playwright Chromium 的虚拟环境中，从仓库根目录运行：

```sh
python scripts/smoke_similar_snippets.py
```

该脚本启动真实 ClipNest 服务并使用临时 SQLite 数据库，验证片段写入和读取、完全重复与近似匹配、打开匹配结果详情，以及无匹配提示，同时检查浏览器错误和 HTTP 5xx。测试数据与数据库会在运行结束后清理，不会改动默认数据库。脚本默认使用 Playwright 浏览器缓存，也可以设置 `PLAYWRIGHT_BROWSERS_PATH` 指向缓存目录，或设置 `PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH` 指向 Chromium 可执行文件。

遇到 `Python Playwright is required` 时，请确认当前 `python` 已安装 `requirements.txt` 中的依赖。遇到 `No cached Chromium executable found` 时，运行 `python -m playwright install chromium`，或检查上述两个浏览器路径变量。若服务无法启动，确认命令在仓库根目录执行，并检查错误输出中是否提示缺少 `uvicorn`、应用依赖或 `src` 导入路径。若烟测报告浏览器错误、HTTP 5xx 或断言失败，请保留首次失败信息，在同一虚拟环境中重新运行以确认问题可复现。

### 中文剪藏与 Markdown 下载冒烟测试

安装应用依赖与 Playwright Chromium 后，在仓库根目录运行以下命令。

```sh
python scripts/smoke_clip_ci_recovery.py
```

脚本使用临时 SQLite 数据库启动真实 ClipNest 服务，在浏览器中保存两条中文剪藏，刷新页面后用正文里的中文关键词搜索，确认只匹配目标剪藏。随后在页面下载 Markdown，比较下载文件与 HTTP 响应正文，再以 UTF-8 核对标题、正文和链接。

运行成功后，终端会打印证据目录。脚本默认在 `$TMPDIR`（未设置时为系统临时目录）下新建目录，也可用 `--artifacts-dir` 指定临时根目录内的父目录，脚本会在其中为本次运行新建子目录。产物包括 `clip-search.png`、`收藏导出.md` 和 `uvicorn.log`。

### 收藏详情连续阅读筛选结果烟测

安装应用依赖后，在项目根目录运行浏览器烟测。脚本会启动真实 ClipNest 服务，使用临时 SQLite 数据库和真实浏览器验证来源筛选、默认新建时间降序、打开详情、首尾提示、连续阅读，以及关闭详情后的焦点与滚动位置恢复；同时确认阅读过程没有改动数据库。它复用 `PLAYWRIGHT_BROWSERS_PATH`（未设置时使用 `~/.cache/ms-playwright`）中的 Chromium，不会重新下载浏览器：

```sh
python3 scripts/smoke_clipnest_current_reading_recovery.py
```

脚本的参数说明也使用简体中文，可运行 `python3 scripts/smoke_clipnest_current_reading_recovery.py --help` 查看。默认会把证据目录建在 `$TMPDIR`（未设置时为系统临时目录）下；如需指定父目录，必须将 `--artifacts-dir` 放在同一临时根目录内，例如 `TMPDIR=/tmp python3 scripts/smoke_clipnest_current_reading_recovery.py --artifacts-dir /tmp/clipnest-reading-evidence`。

成功时会在 `$TMPDIR`（未设置时为系统临时目录）下打印本次证据目录，其中 `run.log` 保存完整烟测输出，`server.log` 保存 FastAPI 服务日志，`filtered-reading.png`、`filtered-reading-detail.png` 和 `filtered-reading-after-close.png` 分别记录筛选列表、详情导航及返回列表状态。烟测只创建合成收藏，不会访问外部网站或改动默认数据库。若 Chromium 报告 `Socket path too long`，可将 `TMPDIR` 改为较短路径后重试。

### CLI、API 与收藏集导出恢复烟测

如果只需检查命令行启动、API 写入与读取、重启后的 SQLite 持久化、标签和关键词组合筛选，以及收藏集书签 HTML 导出，可在仓库根目录直接运行恢复烟测。它使用空临时目录中的数据库和空闲端口，不会改动默认数据库，也不需要浏览器：

```sh
python scripts/smoke_collection_ci_recovery.py
```

脚本通过 `python -m clipnest` 启动服务，调用 `/api/collections`、`/api/clips` 和 `/api/collections/{id}/bookmarks.html`，停止并重启服务后再验证记录及导出内容。成功时会报告重启后仍有 3 条记录、组合筛选命中 1 条，以及 HTML 书签文件包含全部 3 条收藏。

历史执行示例：

```text
PASS: temporary SQLite created and loaded 3 clips after restart; tag=recovery plus content keyword filtering returned 1 clip; /api/collections/{id}/bookmarks.html export contained all 3 records.
```

### 排查

- pytest 报 `No module named 'clipnest'` 时，确认根目录 `pytest.ini` 中保留 `pythonpath = src`，并使用 `python -m pytest -q`；不要删除配置来规避导入失败。
- `TestClient` 相关测试导入失败时，按工作流安装 `httpx` 测试依赖；它不是应用运行依赖。
- Playwright 提示找不到 Chromium 时，确认当前 Python 环境已安装 `playwright`，运行 `python -m playwright install chromium`，或将 `PLAYWRIGHT_BROWSERS_PATH` 指向包含 Chromium 的缓存目录。也可以设置 `PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH` 指定浏览器文件。GitHub Actions 按工作流安装浏览器，本机优先复用已有缓存。
- Ruff 报 `No module named ruff` 时，在运行检查的同一 Python 环境中安装 Ruff。若出现规则错误，请从仓库根目录运行 `python -m ruff check .`，并按 `ruff.toml` 中启用的规则处理输出的文件、行号和规则编号。
- OCR 冒烟测试失败时，运行 `tesseract --list-langs` 确认包含 `chi_sim`、`eng`；中文截图测试还需要 Noto CJK 字体，浏览器测试需要图形环境或 `xvfb-run`。
- 导出相关测试可单独复跑：`PYTHONPATH=src "$CLIPNEST_CI_DIR/venv/bin/python" -m unittest tests/test_bookmark_export.py tests/test_bookmark_export_api.py`、`"$CLIPNEST_CI_DIR/venv/bin/python" scripts/collection_bookmark_export_e2e.py`，以及下文的批量导出与重启复验命令。

### 真实截图文字恢复烟测

此烟测需要本机安装 Tesseract、`chi_sim` 和 `eng` 语言数据，以及上文所列的 Pillow、Node.js、Playwright 和 Chromium。Debian 或 Ubuntu 可按前文安装 Tesseract 与语言包。烟测会从网络下载真实图片（默认来自 Wikimedia Commons），并使用本机 Tesseract 识别；它不生成合成图片，也不模拟 OCR。网络受限或需更换样本时，可设置 `CLIPNEST_IMAGE_TEXT_SAMPLE_URL` 为另一张真实图片的网址。

```sh
"$TMPDIR/venv/bin/python" scripts/image_text_recovery_e2e.py
```

脚本通过浏览器上传真实图片，验证原图保存、本机 OCR、保存修订文字后搜索与高亮，以及应用重启后数据库、原图和搜索结果仍可用。它不验证缺少 Tesseract/语言数据时的安装提示。运行记录、临时数据库、下载图片、日志和截图默认保存在 `$TMPDIR/clipnest-image-text-recovery/` 下的新建运行目录；可用 `CLIPNEST_IMAGE_TEXT_OUTPUT_DIR` 或 `--output-dir` 指定父目录，验证摘要为 `validation.json`。图片文字 smoke 需要网络和 OCR/browser 依赖，不能代替无网络的单元测试。

### 批量导出与重启复验

单独复验批量导出可运行以下命令。脚本通过真实接口保存文字、链接、图片和关联模板，再启动 Chromium 筛选、跨筛选累积选择并下载三种格式。应用停止后会使用同一份 SQLite 数据库重启并重复导出，终端输出收藏 ID、文件大小、ZIP 成员和原图 SHA-256。

```sh
"$TMPDIR/venv/bin/python" -u scripts/smoke.py --bundle-export-only
PYTHONPATH=src "$TMPDIR/venv/bin/python" -m unittest discover -s tests -v
gitleaks detect --source . --no-git --redact --no-banner --exit-code 1
```

