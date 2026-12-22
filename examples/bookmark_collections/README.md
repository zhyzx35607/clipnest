# 收藏集操作示例

以下示例从 ClipNest 首页创建收藏集，把已有剪藏加入其中，再筛选浏览并打开来源网页。假设 ClipNest 已启动，首页为 `http://127.0.0.1:8000/`，且列表里已有一条带 HTTP(S) 来源网址的剪藏。

## 在首页操作

1. 打开首页。在左侧“新建收藏集”输入名称（例如“待读：设计灵感”），点击 `+`。新收藏集创建后会自动打开。
2. 点击左侧“全部剪藏”，回到完整列表。找到要归入清单的已有剪藏，在卡片的下拉框选择刚创建的收藏集，再点击“加入收藏集”。加入按钮只在“全部剪藏”视图中显示。
3. 点击左侧新建的收藏集名称，列表即显示该收藏集中的剪藏。
4. 点击剪藏卡片上显示的来源网址，在新标签页打开原网页。只有保存了有效 HTTP(S) 网址的剪藏会显示来源链接；也可以点击卡片标题打开详情，再点详情中的来源链接。

## 页面定位参考

自动化操作可复用以下选择器：

- 创建：`#collectionName`，提交按钮 `#collectionForm button[type="submit"]`。
- 回到全部剪藏：`#collectionList button[data-action="select-all"]`。
- 选择合集并加入已有剪藏：`#clipList select[data-clip="{clip_id}"]`，然后点击 `#clipList button[data-action="add-clip"][data-id="{clip_id}"]`。
- 选择收藏集浏览：`#collectionList button[data-action="select-collection"][data-id="{collection_id}"]`。
- 点击卡片来源链接：`#clipList .clip-card:has(button[data-action="open-clip"][data-id="{clip_id}"]) .clip-source-link`。该链接以新标签页打开。

## 对应 API

下面的 API 可创建收藏集、将已有剪藏加入并读取筛选结果。先用 `GET /api/clips` 找到已有剪藏的 `id`，用 `GET /api/collections` 查看收藏集的 `id`；将下方示例 ID 替换为实际值。

```sh
BASE_URL=http://127.0.0.1:8000

# 创建收藏集；响应包含新收藏集的 id
curl -sS -X POST "$BASE_URL/api/collections" \
  -H 'Content-Type: application/json' \
  -d '{"name":"待读：设计灵感"}'

# 将已有剪藏加入收藏集；把 12 和 34 分别替换为 collection_id 和 clip_id
curl -i -X PUT "$BASE_URL/api/collections/12/clips/34"

# 按收藏集读取剪藏；将 12 替换为 collection_id
curl -sS "$BASE_URL/api/clips?collection=12"
```

API 只返回数据，不会替浏览器打开来源网页；打开链接请在首页收藏集列表中点击剪藏卡片的来源网址。
