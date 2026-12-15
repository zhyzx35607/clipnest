# ClipNest

ClipNest 是一款在本机运行的网页剪藏与整理工具。你可以保存网页链接、正文、选中文字、截图和备注，再通过收件箱、标签与收藏集整理内容。数据保存在本机 SQLite 数据库中；浏览器书签也可以从 HTML 文件批量导入，或将收藏集和批量选中的网页链接导出。

## 功能

- 保存网页链接、选中的文字或普通文本，并送入收件箱。
- 将浏览器导出的 HTML 书签导入收藏库；导入前可预览，并自动跳过重复链接。
- 将收藏集或批量选择的网页链接导出为 HTML 书签文件，再导入其他浏览器。
- 使用本地浏览器扩展一键保存当前网页标题、网址和可读正文，可编辑正文、选择收藏集，并从成功提示直接打开剪藏。
- 从浏览器书签栏一键剪藏当前网页的标题、网址和可读正文，可在保存前编辑。
- 为剪藏添加和编辑多个标签及备注，并选择收藏集；也可在剪藏详情中管理标签。
- 在收件箱连续整理内容，完成一条后自动进入下一条。
- 按标题、链接、内容、标签或来源域名查找剪藏。
- 按 URL 查找并分组显示重复收藏，逐条查看详情后手动整理；应用不会自动删除或合并收藏。
- 在收藏列表中跨标签或搜索结果批量选择内容，预览数量和文件名后导出 Markdown、JSON 或含原图与索引的 ZIP 压缩包。
- 从收藏列表或剪藏详情将文字、链接和图片加入收藏集，调整条目顺序、移出条目，并编排成主题阅读页或独立 HTML 文件。
- 从多个收藏集选择摘录，调整导出顺序，预览后下载为 Markdown。
- 将截图收藏到本机数据库，用 Tesseract 在本地识别简体中文和英文；可修订识别结果、复制文字，并通过截图文字搜索原图。
- 将常用剪藏保存为填空模板，填写一次重复字段即可实时预览、复制并保存生成文本。
- 保存网页正文快照；即使原网页失效或断网，也能从剪藏详情阅读已保存的内容。
- 将单条剪藏、收藏集或主题阅读页导出为带目录的 EPUB 电子书，方便离线阅读。
- 使用本机 SQLite 文件保存剪藏和整理状态。

## 安装与运行

需要 Python 3.11 或更高版本。以下命令在项目根目录的 macOS、Linux 或其他 POSIX shell 中运行。首次启动会在 `$TMPDIR` 中创建临时虚拟环境，在用户目录创建 ClipNest 数据目录，安装项目依赖，并使用项目源码启动服务：

```sh
export TMPDIR="${TMPDIR:-/tmp}"
mkdir -p "$TMPDIR" "$HOME/ClipNestData"
python3 -m venv "$TMPDIR/venv"
"$TMPDIR/venv/bin/python" -m pip install -r requirements.txt
PYTHONPATH=src "$TMPDIR/venv/bin/python" -m clipnest --db-path "$HOME/ClipNestData/clipnest.sqlite3"
```

然后打开 <http://127.0.0.1:8000> 使用网页界面。命令行默认监听 `127.0.0.1:8000`，也可通过 `--host` 和 `--port` 指定监听地址与端口。开发时如需代码变更后自动重启，可添加 `--reload`；运行 `PYTHONPATH=src "$TMPDIR/venv/bin/python" -m clipnest --help` 可查看全部选项。

### 数据目录与备份

未指定数据库路径时，ClipNest 会在启动时的当前工作目录中使用 `clipnest.sqlite3`。上面的命令将数据库放在仓库外的 `$HOME/ClipNestData/clipnest.sqlite3`。也可以使用 `--db-path /path/to/clipnest.sqlite3` 指定其他位置，或设置 `CLIPNEST_DB_PATH` 环境变量；命令行参数优先于环境变量。剪藏、截图原图及识别文字、网页正文快照和填空模板都保存在数据库中。备份或迁移时请保留该 SQLite 文件。

个人数据库、浏览器书签 HTML、截图以及 Markdown、JSON、ZIP、EPUB 等导出文件可能包含个人内容，请保存在仓库外，不要提交到版本库。仓库的 `.gitignore` 会忽略 `*.sqlite3` 和 `*.db`，但不会忽略所有导出文件；提交前请检查 `git status`。`$TMPDIR/venv` 和临时缓存可能会被系统清理；若虚拟环境已被清理，请重新运行上面的安装命令，再使用原来的数据库路径启动。

### 停止与重启

在运行服务的终端按 `Ctrl+C` 停止。之后可在新的终端窗口回到项目根目录，再运行相同命令，并保持数据库路径不变，即可继续使用已有内容：

```sh
export TMPDIR="${TMPDIR:-/tmp}"
PYTHONPATH=src "$TMPDIR/venv/bin/python" -m clipnest --db-path "$HOME/ClipNestData/clipnest.sqlite3"
```

如需改用环境变量指定数据库，可在启动前运行 `export CLIPNEST_DB_PATH=/path/to/clipnest.sqlite3`，再省略 `--db-path`。

如果首次安装时自定义了 `TMPDIR`，新终端也需要设置相同的值，才能找到原来的虚拟环境。虚拟环境与收藏数据库相互独立；重建虚拟环境不会清空收藏，但重启时必须继续指定原来的数据库路径。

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

## 导入浏览器书签

1. 在浏览器的书签管理器中使用导出功能，将书签保存为 HTML 文件。Chrome、Edge、Firefox 等浏览器的菜单名称和位置可能不同；请选择浏览器原生导出的书签 HTML 文件。
2. 启动 ClipNest，在应用中打开“设置”页面的“导入浏览器书签”区域，选择导出的 `.html` 或 `.htm` 文件。
3. 选择文件夹处理方式。默认会将完整文件夹路径作为一个标签，路径中的多层文件夹按“父文件夹 / 子文件夹”合并；也可选择按路径创建或复用收藏集。未分类书签不会分配文件夹标签或收藏集。
4. 选择重复项处理方式。默认跳过重复网址；也可选择更新已有剪藏，用书签中的标题、描述和文件夹信息替换对应字段。重复网址包括文件内重复项和收藏库已有网址；更新或跳过都不会创建重复剪藏。
5. 点击“预览书签”。预览会展示标题、网址、原文件夹、重复项和无效项数量；无效网址会标记为无法导入。预览仅用于检查，不会写入收藏库；若文件包含超过 100 条书签，列表只显示前 100 条，但统计仍包括全部条目。
6. 检查预览后点击“确认导入”。ClipNest 会再次检查链接并应用所选的重复项处理方式，页面会显示新增、更新和跳过的数量。可重复导入同一文件而不产生重复网址。

导入会保存书签标题、网址、描述和文件夹路径，不会抓取网页正文；仅支持 `http` 和 `https` 地址。成功后可在剪藏列表中按标题、网址或文件夹标签搜索筛选并打开剪藏，再从详情访问原网页。要在真实网页中实跑预览、确认、SQLite 保存及重启后列表验证，可运行：

```sh
python scripts/smoke_bookmark_html_import.py
```

## 搜索、筛选与归档剪藏

打开首页，在“筛选剪藏”区域组合查找条件。筛选条件会在输入或选择后自动更新列表，也可以点击“筛选”立即提交。

- “分类（收藏集）”下拉菜单默认显示“全部剪藏”，选择收藏集后只显示其中的剪藏，并按收藏集中的阅读顺序排列。
- “归档状态”可切换“全部状态”“未归档”或“已归档”，并可与收藏集、标签、来源域名和搜索条件组合使用。
- 搜索框会查找标题、网址、备注、正文、标签、来源域名、网页正文快照和已保存的修订截图文字。搜索不区分大小写。
- “输入标签”支持从已有标签提示中选择，也可以输入标签名称。它会匹配包含该标签的剪藏。
- “输入来源域名”支持从已有来源提示中选择，也可以输入域名。
- 多个字段会同时生效，只有满足全部条件的剪藏会显示。点击“清除筛选”会恢复全部剪藏。

在搜索框中用直引号（`"离线阅读"`）或弯引号（`“离线阅读”`）括住文字，即可搜索完整短语。结果会标出匹配来源，并在摘要中高亮短语。命中剪藏内容或已保存网页正文快照时，点击“打开并定位”会打开剪藏并滚动到正文中的匹配处。只命中标题、标签等收藏信息，或没有已保存正文时，可点击“打开剪藏”。详情会说明无法定位原文。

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

列表中的已选剪藏会在更换筛选条件后保留，因此可以跨多个收藏集、标签或搜索结果累积选择。筛选并多选收藏后可直接导出 Markdown（`.md`），每条内容会包含标题、原始链接、备注和收藏时间。需要归档整理时，勾选剪藏后点击“批量归档”可将其从待处理内容中收起；在“已归档”筛选中勾选内容并点击“取消归档”，即可恢复到未归档列表。归档状态保存在 SQLite 数据库中，重启服务后仍会保留。未选择剪藏时，页面会提示先选择条目；重复归档、重复取消归档或条目不存在时，操作结果会显示相应中文反馈及成功、失败数量。

### 实跑验证 Markdown 导出

在项目根目录运行以下命令，实跑验证 Markdown 导出：

```sh
python scripts/smoke_markdown_export.py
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

## 查找重复收藏并逐条确认整理

在收藏列表中查看重复收藏时，ClipNest 会按 URL 显示重复分组，并提供组内每条收藏的详情。请逐条核对后自行手动处理需要整理的收藏；重复分组仅用于查找，应用不会自动删除或合并条目。

在项目根目录运行以下命令，可实跑检查重复分组及每条收藏详情的展示：

```sh
python scripts/smoke_duplicate_bookmarks.py
```

## 批量导出书签 HTML 并导入浏览器

在首页的剪藏列表中勾选需要导出的剪藏，或点击“全选当前结果”选择当前列表中的全部结果，再点击“下载已选书签 HTML”。导出文件会按收藏集名称建立文件夹；未归入收藏集的剪藏放入“未分类”文件夹。文件只包含有效的 `http` 和 `https` 网页链接；文字、图片剪藏及没有有效网址的剪藏不会成为书签。

下载完成后，在目标浏览器的书签管理器中选择“导入书签”或“从 HTML 文件导入”，选中刚下载的 `.html` 文件并确认。Chrome、Edge、Firefox 等浏览器的菜单名称和位置可能不同；导入后，浏览器会将 HTML 中的链接加入书签。

## 将收藏集导出为浏览器书签

在首页打开要导出的收藏集，点击剪藏列表上方的“下载书签 HTML”，将文件保存到本机。随后在目标浏览器的书签管理器中选择“导入书签”或“从 HTML 文件导入”，选中下载的文件并确认；各浏览器的菜单名称和位置可能不同。导出的书签会放在以收藏集名称命名的文件夹中。

导出文件只包含有效的 `http` 和 `https` 网页链接，不包含没有有效网址的剪藏。如果下载提示有链接被省略，提示中的数量就是未导出的剪藏数；若收藏集没有可导出的有效网页链接，页面会提示无法下载。

## 保存网页正文并离线阅读

1. 在首页或“快速剪藏”页输入要保存的网页地址。网页需在抓取时可访问。
2. 勾选“保存时同时抓取网页正文快照”并保存剪藏。成功提示会显示抓取到的标题和正文字符数；如果抓取失败，剪藏仍会保存，并提示快照未能保存。
3. 打开剪藏详情即可阅读已保存的标题和正文，也可通过原网页链接返回来源页面。若这条剪藏还没有快照，在详情中点击“抓取并保存网页正文”；已有快照时可点击“重新抓取正文快照”更新内容。

此处的正文快照由 ClipNest 服务在保存剪藏后重新请求网页生成；浏览器扩展则在保存剪藏时从当前打开的页面提取可读正文，直接作为剪藏内容保存。正文快照写入与剪藏相同的 SQLite 数据库，因此重启 ClipNest 后仍可打开。阅读快照时不需要原网页保持可用或设备联网；重新抓取时则需要能够访问原网页。

## 划重点、添加批注和回看摘录

先为网页剪藏保存正文快照，再从剪藏详情点击“阅读离线正文”。在阅读页选中要记住的文字，点击“添加摘录”，可填写批注后点击“保存摘录”。在“本篇摘录”列表中可删除不再需要的摘录。

剪藏详情和收藏集视图会汇总摘录及其批注。点击摘录可打开对应剪藏的离线正文并跳到原文位置。摘录和正文快照保存在本机 SQLite 数据库中，重启 ClipNest 后仍可回看。

## 将所选收藏导出为 Markdown

在首页“剪藏”列表中勾选要整理的网页、文字、链接或图片收藏。列表下方会显示已选剪藏及导出顺序，可用“上移”或“下移”调整；点击“预览导出”检查标题、已保存内容和原始链接，再点击“下载所选内容”保存 Markdown（`.md`）文件。每条剪藏会保留类型和可用的来源链接。

导出只使用本机已保存的资料，不会为了补全文字重新抓取网页。网页或链接没有已保存正文时，会如实注明；已保存的备注单独标为备注，不会冒充正文。其他没有已保存文字的收藏也不会被补写或扩写。图片收藏优先使用当前已保存的修订文字；没有修订文字时，已保存的原始识别结果会明确标注为“原始识别结果”。导出不会重新识别图片、抓取来源或修改原收藏。

## 整理收件箱

点击首页的待整理数量或导航栏中的“待整理”，即可补充或修改标题、多个标签和备注，并选择要归入的收藏集；多个标签用逗号分隔。剪藏详情也可查看和编辑标签。保存修改后标签会保留在本机数据库中，重启 ClipNest 后仍可查找和筛选。点击“完成并整理下一条”保存修改并继续处理。收藏集可以从导航栏打开和管理，搜索框支持查找标题、链接、内容、标签和来源域名。

在首页“筛选剪藏”区域，可在“输入标签”框中选择已有标签提示或输入标签，再按需填写搜索词和来源域名，点击“筛选”组合条件查找剪藏；点击“清除筛选”可恢复完整列表。

在搜索框中用直引号（`"离线阅读"`）或弯引号（`“离线阅读”`）括住文字，即可搜索完整短语。结果会标出匹配来源，并在摘要中高亮短语。命中剪藏内容或已保存网页正文快照时，点击“打开并定位”会打开剪藏并滚动到正文中的匹配处。只命中标题、标签等收藏信息，或没有已保存正文时，可点击“打开剪藏”。详情会说明无法定位原文。

## 批量导出收藏

在首页的“筛选剪藏”区域，可按标签、来源域名或搜索词筛选当前列表。勾选单条剪藏旁的复选框，或点击“全选当前结果”一次选择当前筛选结果。已选内容会在更改标签或搜索条件后保留，因此可以分批筛选并累积选择；“清空已选”会取消全部选择。

选择完成后点击“预览导出”。预览会显示内容数量、标题和预计下载文件名。可在此选择 Markdown（`.md`）、JSON（`.json`）或压缩包（`.zip`），确认后点击“下载所选内容”。文字、图片和链接剪藏会保留标题、标签、创建时间与来源；有正文、备注或图片识别文字时也会一并写入索引。Markdown 文件可直接阅读，JSON 适合程序处理。ZIP 包含中文 Markdown 与 JSON 索引，以及所选截图的原始图片文件。

导出文件由本机 ClipNest 服务生成并通过浏览器下载。ZIP 中的原图位于 `图片/` 目录，索引记录图片文件名，方便和对应剪藏核对。

## 保存和使用填空模板

在剪藏详情中点击“转为填空模板”，或从“填空模板”页面新建模板。编辑模板名称和正文时，用 `{{字段名}}` 标记需要填写的内容，例如：

```text
{{姓名}}，您好！项目 {{项目}} 将于 {{日期}} 发布，请提前做好准备。{{姓名}}，谢谢配合。
```

打开模板后，ClipNest 会为每个不同字段生成一个输入框；同名字段（如示例中的“姓名”）只需填写一次。输入时，“生成预览”会同步显示完整通知。确认后可以复制预览文本，也可以点击“保存生成结果”将成文保存为普通文字剪藏，之后可通过现有搜索和收藏功能查找、整理。模板会保存在本机数据库中，重启应用后仍可在“填空模板”页面搜索、打开、编辑并继续使用。

## 整理主题合集并导出 HTML

主题阅读页可以将相关的文字、链接和图片剪藏编成一份可连续阅读的清单。先在首页左侧“新建收藏集”处创建收藏集，再从首页剪藏卡片或剪藏详情的“收藏集”区域选择目标收藏集，点击“加入收藏集”。加入收藏集不会移除或删除原剪藏。首页打开某个收藏集后，可在剪藏卡片上点击“上移”或“下移”调整顺序，也可点击“移出收藏集”；详情页的“收藏集”区域也可以移出剪藏。

打开导航栏的“主题阅读页”（`/topics`），点击“新建主题页”，填写主题标题和简介，选择来源收藏集，再勾选要加入清单的剪藏。用阅读顺序列表中的上移、下移按钮编排条目，也可以移除不需要的条目；这不会删除收藏集中的原剪藏。点击“创建主题页”保存后，可在页面中打开阅读页检查标题、简介和内容顺序。后续可在“主题阅读页”列表中编辑主题页，或删除整份主题页。

在阅读页点击“下载独立 HTML”即可导出网页文件。下载完成后打开 `.html` 文件即可阅读，适合本机归档或通过文件方式分享。阅读页也提供 `/read/{share_id}` 格式的本地分享链接，例如服务地址为 `http://127.0.0.1:8000` 时，链接为 `http://127.0.0.1:8000/read/{share_id}`。本地分享链接需要读者能够访问 ClipNest 服务，且服务保持运行；下载的 HTML 文件可独立打开。合集数据保存在本机 SQLite 数据库中，导出的 HTML 是单独文件。

删除主题页后，对应的本地分享链接会失效；原剪藏仍保留在收藏库中。

## 导出 EPUB 离线阅读

ClipNest 可以把单条剪藏、收藏集或主题阅读页打包成 EPUB 电子书。书中包含剪藏标题、摘要、正文和可点击的原文链接，并提供可在电子书阅读器中浏览的目录。导出文件会直接下载到浏览器默认下载目录；将 `.epub` 文件传入支持 EPUB 的阅读器后即可离线阅读。

单条剪藏：打开剪藏详情，在对话框中点击“下载 EPUB”。收藏集：在首页选中收藏集，在剪藏列表右侧点击“下载 EPUB”。主题阅读页：在 `/topics` 打开已有主题页的阅读页，再点击标题下方的“下载 EPUB”；书中剪藏会遵循主题页编排的顺序。空收藏集或没有剪藏的主题页会显示简体中文提示，说明当前没有可导出的剪藏并建议先添加剪藏。

导出由本机 ClipNest 服务生成，不会把文件上传到外部服务。若剪藏有已保存的网页正文快照，EPUB 会优先使用完整快照；没有快照时使用剪藏已保存的文字内容。若两者都没有正文，章节会显示“暂无正文内容”，但标题、已有摘要和有效的原文链接仍会保留。

## 开发检查

应用需要 Python 3.11 或更高版本。若要在 Ubuntu 中从全新环境复跑 CI，请使用工作流配置的 Python 3.12、Node.js 22，并安装 Tesseract、测试字体和虚拟显示依赖。`requirements.txt` 是应用运行依赖；测试还需要 Pillow、httpx2、pytest 和 ruff。

### 常用烟测

在仓库根目录运行以下命令，可验证服务启动与重启持久化、搜索筛选和导出：

```sh
export TMPDIR="${TMPDIR:-/tmp}"
export PATH="$TMPDIR/venv/bin:$PATH"
export PYTHONPATH=src
python scripts/smoke_restart_collection.py
python scripts/smoke_collection_ci_recovery.py
python scripts/smoke_search_filter.py
python scripts/smoke.py --bundle-export-only
bash scripts/smoke_image_text_recovery.sh
```

`smoke_restart_collection.py` 使用临时数据库，实际停止并重启服务，通过 HTTP 和浏览器核对收藏、搜索、域名筛选、重复分组及 HTML 导出。核验摘要输出到终端，截图和浏览器下载的书签文件保存在 `$TMPDIR` 下的临时目录。它需要 Python Playwright 和可用的 Chromium。`smoke_collection_ci_recovery.py` 和 `smoke_search_filter.py` 使用临时数据库，不依赖浏览器。批量导出烟测需要 Node.js、已通过 `npm ci` 安装的 Playwright 依赖，以及可用的 Chromium。截图 OCR 烟测还需要 `tesseract-ocr`、`chi_sim` 和 `eng` 语言数据、浏览器依赖及网络，以下载真实测试图片。完整命令与步骤见下文对应烟测章节。

CI 也会运行 `smoke_restart_collection.py`，并将仅含合成示例收藏的截图保存为 `collection-restart-screenshot` 构件；不会上传 SQLite 数据库或个人导出文件。

### 本地重启恢复烟测

运行以下命令可启动真实 ClipNest 服务，向临时 SQLite 数据库写入 3 条示例收藏，停止并重启服务，再检查收藏恢复、标签与正文关键词组合筛选及收藏集 HTML 书签导出：

```sh
export TMPDIR="${TMPDIR:-/tmp}"
PYTHONPATH=src "$TMPDIR/venv/bin/python" scripts/smoke_collection_ci_recovery.py
```

烟测在 `$TMPDIR` 下创建并自动清理独立的临时数据库，不会读取或修改 `$HOME/ClipNestData/clipnest.sqlite3` 中的个人收藏。通过时会输出：

```text
PASS: temporary SQLite created and loaded 3 clips after restart; tag=recovery plus content keyword filtering returned 1 clip; /api/collections/{id}/bookmarks.html export contained all 3 records.
```

### CI 根因与恢复结果

仓库采用 `src` 布局，测试通过 `import clipnest` 导入应用；根目录 `pytest.ini` 在提交 `1d587639213a68ffb5865be06eb2da9e230b306a` 加入 `pythonpath = src`。当前 CI 工作流从仓库根目录执行 `python -m pytest -q`，该配置已在当前基线中生效；本轮未改动收藏持久化或筛选业务代码。

本次无法读取历史失败运行的 GitHub Actions 原始日志（访问返回 403，且当前 `gh` 未登录），因此不能确认原始红灯的完整堆栈、运行环境或最终根因；以下只记录可复现的本地对照，不冒充远端原始日志。复现环境为 Python `3.12.3`、pytest `8.4.2`、pluggy `1.7.0`、Linux `6.8.0-155-generic`，工作目录为仓库根目录，`PYTHONPATH` 未设置。

```text
# 对照：禁用 pytest.ini，且未设置 PYTHONPATH
$ env -u PYTHONPATH python -m pytest -q -c /dev/null
________________ ERROR collecting tests/test_bookmark_export.py ________________
ImportError while importing test module 'tests/test_bookmark_export.py'.
Traceback:
  File "<python>/importlib/__init__.py", line 90, in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
  File "tests/test_bookmark_export.py", line 8, in <module>
    from clipnest.bookmark_export import export_bookmarks_html
ModuleNotFoundError: No module named 'clipnest'
!!!!!!!!!!!!!!!! Interrupted: 10 errors during collection !!!!!!!!!!!!!!!!
exit=2

# 实际 CI 命令：启用仓库 pytest.ini，仍未设置 PYTHONPATH
$ env -u PYTHONPATH python -m pytest -q
29 passed, 1 warning in 22.61s
exit=0
```

禁用配置的对照实验将 `/dev/null` 设为 pytest 配置，因而 `rootdir` 变为 `/dev`，错误摘要中的 `../../../dev/tests/test_*.py` 是该实验的相对收集路径，并非独立根因。实验确认缺少源码导入路径时会发生 `ModuleNotFoundError`，而启用仓库配置后标准命令通过；但当前工作流不带 `-c /dev/null`，所以此实验本身不能证明它就是原始 CI 红灯根因。工作流实际命令、本地烟测与测试结果均未显示收藏业务缺陷，故没有强改业务代码。工作流仍安装 `httpx2`，并新增真实应用烟测覆盖收藏创建、重启恢复、标签与正文关键词组合筛选和现有书签导出入口。

CI 工作流末尾会在所有检查通过后打印 `CI_GREEN head_sha=<完整提交 SHA>`。本轮交付记录以该输出绑定本地完整工作流结论；当前环境无法查询远端 Actions 状态时，不将本地验证冒称为 GitHub Actions 运行结果。

### 冷启动并复跑 CI

以下命令从新建的临时目录安装 Python 和 npm 依赖，然后按工作流次序运行编译、测试、代码检查和冒烟测试。系统依赖安装命令适用于 Ubuntu。GitHub Actions 会安装 Chromium；本机已有浏览器时复用默认缓存，不要重复下载：

```sh
sudo apt-get update
sudo apt-get install --yes tesseract-ocr tesseract-ocr-chi-sim tesseract-ocr-eng fonts-noto-cjk xvfb
export TMPDIR="${TMPDIR:-/tmp}"
export CLIPNEST_CI_DIR="$(mktemp -d "$TMPDIR/clipnest-ci.XXXXXX")"
export PIP_CACHE_DIR="$CLIPNEST_CI_DIR/pip-cache"
export npm_config_cache="$CLIPNEST_CI_DIR/npm-cache"
export PLAYWRIGHT_BROWSERS_PATH="${PLAYWRIGHT_BROWSERS_PATH:-$HOME/.cache/ms-playwright}"
python3.12 -m venv "$CLIPNEST_CI_DIR/venv"
export PATH="$CLIPNEST_CI_DIR/venv/bin:$PATH"
"$CLIPNEST_CI_DIR/venv/bin/python" -m pip install -r requirements.txt Pillow httpx2 pytest ruff
npm ci --cache "$npm_config_cache"
"$CLIPNEST_CI_DIR/venv/bin/python" -m compileall -q src scripts
"$CLIPNEST_CI_DIR/venv/bin/python" -m pytest -q
"$CLIPNEST_CI_DIR/venv/bin/python" scripts/smoke_bulk_url_capture.py
"$CLIPNEST_CI_DIR/venv/bin/python" scripts/smoke_search_filters.py
"$CLIPNEST_CI_DIR/venv/bin/python" scripts/smoke_search_filter.py
"$CLIPNEST_CI_DIR/venv/bin/python" scripts/smoke_archive_filter.py
"$CLIPNEST_CI_DIR/venv/bin/python" scripts/smoke_markdown_export.py
"$CLIPNEST_CI_DIR/venv/bin/python" scripts/smoke_restart_collection.py
"$CLIPNEST_CI_DIR/venv/bin/ruff" check .
"$CLIPNEST_CI_DIR/venv/bin/python" scripts/smoke_collection_ci_recovery.py
"$CLIPNEST_CI_DIR/venv/bin/python" scripts/smoke_bookmark_html_import.py
PYTHONPATH=src "$CLIPNEST_CI_DIR/venv/bin/python" -m unittest tests/test_bookmark_export.py tests/test_bookmark_export_api.py
"$CLIPNEST_CI_DIR/venv/bin/python" scripts/collection_bookmark_export_e2e.py
PYTHONPATH=src "$CLIPNEST_CI_DIR/venv/bin/python" -m unittest tests/test_image_text.py
"$CLIPNEST_CI_DIR/venv/bin/python" scripts/image_text_e2e.py
PYTHONPATH=src "$CLIPNEST_CI_DIR/venv/bin/python" -m unittest tests/test_text_compare.py
PYTHONPATH=src "$CLIPNEST_CI_DIR/venv/bin/python" -m unittest tests/test_quoted_search.py tests/test_bookmark_tags.py
bash scripts/smoke_quoted_search.sh
bash scripts/smoke_bookmark_tags.sh
PYTHONPATH=src "$CLIPNEST_CI_DIR/venv/bin/python" -m unittest tests/test_browser_capture.py
"$CLIPNEST_CI_DIR/venv/bin/python" scripts/browser_capture_e2e.py
"$CLIPNEST_CI_DIR/venv/bin/python" scripts/smoke.py
```

若在 macOS、其他 Linux 发行版或非 CI 的 Python/Node 版本中运行，请将系统依赖安装步骤替换为对应平台的安装方式；OCR 和浏览器烟测仍分别需要 Tesseract 语言包、字体、Chromium 与图形环境或 `xvfb-run`。

### CLI、API 与收藏集导出恢复烟测

如果只需检查命令行启动、API 写入与读取、重启后的 SQLite 持久化、标签和关键词组合筛选，以及收藏集书签 HTML 导出，可在仓库根目录直接运行恢复烟测。它使用空临时目录中的数据库和空闲端口，不会改动默认数据库，也不需要浏览器：

```sh
python scripts/smoke_collection_ci_recovery.py
```

脚本通过 `python -m clipnest` 启动服务，调用 `/api/collections`、`/api/clips` 和 `/api/collections/{id}/bookmarks.html`，停止并重启服务后再验证记录及导出内容。成功时会报告重启后仍有 3 条记录、组合筛选命中 1 条，以及 HTML 书签文件包含全部 3 条收藏。

本轮实际执行输出为：

```text
PASS: temporary SQLite created and loaded 3 clips after restart; tag=recovery plus content keyword filtering returned 1 clip; /api/collections/{id}/bookmarks.html export contained all 3 records.
```

### 排查

- pytest 报 `No module named 'clipnest'` 时，确认根目录 `pytest.ini` 中保留 `pythonpath = src`，并使用 `python -m pytest -q`；不要删除配置来规避导入失败。
- `TestClient` 相关测试导入失败时，按工作流安装 `httpx2` 测试依赖；它不是应用运行依赖。
- Playwright 提示找不到 Chromium 时，确认已安装 Node 依赖并将 `PLAYWRIGHT_BROWSERS_PATH` 指向包含 Chromium 的缓存目录；GitHub Actions 按工作流安装浏览器，本机优先复用已有缓存。
- OCR 冒烟测试失败时，运行 `tesseract --list-langs` 确认包含 `chi_sim`、`eng`；中文截图测试还需要 Noto CJK 字体，浏览器测试需要图形环境或 `xvfb-run`。
- 导出相关测试可单独复跑：`PYTHONPATH=src "$CLIPNEST_CI_DIR/venv/bin/python" -m unittest tests/test_bookmark_export.py tests/test_bookmark_export_api.py`、`"$CLIPNEST_CI_DIR/venv/bin/python" scripts/collection_bookmark_export_e2e.py`，以及下文的批量导出与重启复验命令。

### 真实截图文字恢复烟测

此烟测需要本机安装 Tesseract、`chi_sim` 和 `eng` 语言数据，以及上文所列的 Pillow、Node.js、Playwright 和 Chromium。Debian 或 Ubuntu 可按前文安装 Tesseract 与语言包。烟测会从网络下载真实图片（默认来自 Wikimedia Commons），并使用本机 Tesseract 识别；它不生成合成图片，也不模拟 OCR。网络受限或需更换样本时，可设置 `CLIPNEST_IMAGE_TEXT_SAMPLE_URL` 为另一张真实图片的网址。

```sh
bash scripts/smoke_image_text_recovery.sh
```

脚本通过浏览器上传真实图片，验证原图保存、本机 OCR、保存修订文字后搜索与高亮，以及应用重启后数据库、原图和搜索结果仍可用。它不验证缺少 Tesseract/语言数据时的安装提示。运行记录、临时数据库、下载图片、日志和截图默认保存在 `$TMPDIR/clipnest-image-text-recovery/` 下的新建运行目录；可用 `CLIPNEST_IMAGE_TEXT_OUTPUT_DIR` 或 `--output-dir` 指定父目录，验证摘要为 `validation.json`。图片文字 smoke 需要网络和 OCR/browser 依赖，不能代替无网络的单元测试。

### 批量导出与重启复验

单独复验批量导出可运行以下命令。脚本通过真实接口保存文字、链接、图片和关联模板，再启动 Chromium 筛选、跨筛选累积选择并下载三种格式。应用停止后会使用同一份 SQLite 数据库重启并重复导出，终端输出收藏 ID、文件大小、ZIP 成员和原图 SHA-256。

```sh
"$TMPDIR/venv/bin/python" -u scripts/smoke.py --bundle-export-only
PYTHONPATH=src "$TMPDIR/venv/bin/python" -m unittest discover -s tests -v
gitleaks detect --source . --no-git --redact --no-banner --exit-code 1
```

