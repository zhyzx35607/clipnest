const DEFAULT_SERVER_URL = "http://127.0.0.1:8000";

const serverUrlInput = document.querySelector("#serverUrl");
const refreshButton = document.querySelector("#refreshCollections");
const pageTitle = document.querySelector("#pageTitle");
const pageUrl = document.querySelector("#pageUrl");
const pageState = document.querySelector("#pageState");
const pageContent = document.querySelector("#pageContent");
const collectionSelect = document.querySelector("#collection");
const tagsInput = document.querySelector("#tags");
const status = document.querySelector("#status");
const saveButton = document.querySelector("#saveClip");
const savedResult = document.querySelector("#savedResult");
const openClipLink = document.querySelector("#openClip");
const similarWarning = document.createElement("section");
similarWarning.hidden = true;
similarWarning.setAttribute("aria-live", "polite");
similarWarning.style.cssText = "margin: 10px 0; padding: 10px; border: 1px solid #d8b984; border-radius: 9px; background: #fff8e9; color: #654622; font-size: 12px;";
const similarHeading = document.createElement("h2");
similarHeading.textContent = "发现可能相似的剪藏";
similarHeading.style.cssText = "margin: 0 0 5px; font-size: 13px;";
const similarMessage = document.createElement("p");
similarMessage.style.cssText = "margin: 0 0 8px; line-height: 1.5;";
const similarList = document.createElement("ul");
similarList.style.cssText = "display: grid; gap: 7px; margin: 0 0 10px; padding: 0; list-style: none;";
const confirmSimilarButton = document.createElement("button");
confirmSimilarButton.type = "button";
confirmSimilarButton.textContent = "仍要保存新剪藏";
confirmSimilarButton.style.cssText = "width: 100%; min-height: 34px; border: 0; border-radius: 7px; background: #8a5935; color: white; font-weight: 700; cursor: pointer;";
similarWarning.append(similarHeading, similarMessage, similarList, confirmSimilarButton);
saveButton.before(similarWarning);

let activePage = null;
let pendingConfirmedPayload = null;
let saveBusy = false;

class ApiError extends Error {
  constructor(statusCode, detail) {
    const message = typeof detail === "string"
      ? detail
      : detail?.message || "ClipNest 请求失败，请检查应用状态";
    super(message);
    this.status = statusCode;
    this.detail = detail;
  }
}

function setStatus(message) {
  status.textContent = message;
}

function serverOrigin() {
  let server;
  try {
    server = new URL(serverUrlInput.value.trim());
  } catch {
    throw new Error("请输入有效的 ClipNest 地址，例如 http://127.0.0.1:8000");
  }
  if (!["http:", "https:"].includes(server.protocol) || server.username || server.password) {
    throw new Error("ClipNest 地址必须使用 http 或 https，且不能包含账号信息");
  }
  serverUrlInput.value = server.origin;
  return server;
}

function selectedTags() {
  const tags = tagsInput.value
    .split(/[，,;；\n]/)
    .map((tag) => tag.trim())
    .filter(Boolean);
  return [...new Set(tags)];
}

async function ensureServerPermission(server, allowPrompt) {
  const originPattern = `${server.origin}/*`;
  if (allowPrompt) {
    const approved = await chrome.permissions.request({ origins: [originPattern] });
    if (!approved) {
      throw new Error("请允许扩展访问这个 ClipNest 地址，然后重试");
    }
    return;
  }

  const granted = await chrome.permissions.contains({ origins: [originPattern] });
  if (!granted) {
    throw new Error("请点击“连接”并允许扩展访问这个 ClipNest 地址");
  }
}

async function apiRequest(path, options = {}, allowPrompt = false) {
  const server = serverOrigin();
  await ensureServerPermission(server, allowPrompt);
  let response;
  try {
    response = await fetch(`${server.origin}${path}`, {
      cache: "no-store",
      ...options,
    });
  } catch {
    throw new Error("无法连接 ClipNest，请确认地址正确且应用正在运行");
  }

  const result = await response.json();
  if (!response.ok) {
    throw new ApiError(response.status, result.detail);
  }
  return result;
}

function clipSource(clip) {
  const labels = { web: "网页", link: "网页", text: "文字", image: "图片" };
  const label = labels[clip.source_type] || (clip.url ? "网页" : "剪藏");
  return clip.url ? `${label} · ${clip.url}` : label;
}

function clipExcerpt(clip) {
  const excerpt = [clip.content, clip.notes]
    .find((value) => typeof value === "string" && value.trim())
    ?.trim();
  if (!excerpt) return "没有可预览的正文或备注";
  return excerpt.length > 240 ? `${excerpt.slice(0, 240)}…` : excerpt;
}

function clearSimilarWarning() {
  pendingConfirmedPayload = null;
  similarList.replaceChildren();
  similarMessage.textContent = "";
  similarWarning.hidden = true;
}

function invalidateSimilarWarning() {
  if (similarWarning.hidden) return;
  clearSimilarWarning();
  setStatus("网页内容或保存选项已修改，请重新保存以检查相似剪藏。");
}

function renderSimilarWarning(detail, payload) {
  pendingConfirmedPayload = payload;
  similarMessage.textContent = detail.message || "请先核对已有剪藏，再确认是否继续保存。";
  similarList.replaceChildren();

  for (const clip of Array.isArray(detail.clips) ? detail.clips : []) {
    const item = document.createElement("li");
    item.style.cssText = "padding: 8px; border: 1px solid #e4d5bc; border-radius: 7px; background: #fffdf8; overflow-wrap: anywhere;";
    const title = document.createElement("strong");
    title.textContent = clip.title || "无标题剪藏";
    title.style.cssText = "display: block; margin-bottom: 3px;";
    const source = document.createElement("p");
    source.textContent = `来源：${clipSource(clip)}`;
    source.style.cssText = "margin: 0 0 4px; color: #765c3d; font-size: 11px;";
    const excerpt = document.createElement("p");
    excerpt.textContent = clipExcerpt(clip);
    excerpt.style.cssText = "margin: 0 0 5px; line-height: 1.45; white-space: pre-wrap;";
    item.append(title, source, excerpt);

    if (clip.id !== undefined && clip.id !== null) {
      const link = document.createElement("a");
      link.href = `${serverOrigin().origin}/?clip=${encodeURIComponent(clip.id)}`;
      link.target = "_blank";
      link.rel = "noopener";
      link.textContent = "在收藏库中查看";
      link.style.cssText = "color: #24573a; font-weight: 700; text-underline-offset: 2px;";
      item.append(link);
    }
    similarList.append(item);
  }

  similarWarning.hidden = false;
}

async function loadCollections(allowPrompt = false) {
  refreshButton.disabled = true;
  refreshButton.textContent = "连接中";
  setStatus("");
  try {
    const collections = await apiRequest("/api/collections", {}, allowPrompt);
    await chrome.storage.local.set({ serverUrl: serverOrigin().origin });
    const previousSelection = collectionSelect.value;
    collectionSelect.replaceChildren(new Option("不加入收藏集", ""));
    for (const collection of collections) {
      collectionSelect.add(new Option(collection.name, String(collection.id)));
    }
    const { collectionId } = await chrome.storage.local.get("collectionId");
    const savedSelection = previousSelection || collectionId || "";
    if ([...collectionSelect.options].some((option) => option.value === savedSelection)) {
      collectionSelect.value = savedSelection;
    }
    setStatus(collections.length ? "收藏集已更新" : "连接成功，还没有收藏集");
  } catch (error) {
    setStatus(error.message);
  } finally {
    refreshButton.disabled = false;
    refreshButton.textContent = "连接";
  }
}

async function readActivePage() {
  const [tab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  if (!tab || typeof tab.id !== "number") {
    pageState.textContent = "未找到网页";
    setStatus("请先在普通网页上打开扩展");
    return;
  }

  let details = {};
  try {
    const [result] = await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      func: () => {
        const readText = (element) =>
          (element?.innerText || element?.textContent || "")
            .replace(/[ \t]+\n/g, "\n")
            .replace(/\n[ \t]+/g, "\n")
            .replace(/\n{3,}/g, "\n\n")
            .trim();
        const content = [...document.querySelectorAll("article, main")]
          .map(readText)
          .filter(Boolean)
          .sort((left, right) => right.length - left.length)[0] || readText(document.body);

        return {
          title: document.title,
          url: location.href,
          content,
        };
      },
    });
    details = result?.result || {};
  } catch {
    details = {};
  }

  const url = details.url || tab.url || "";
  const title = details.title || tab.title || url;
  activePage = { title, url };
  pageTitle.textContent = title || "无标题网页";
  pageUrl.textContent = url || "无法读取网页地址";
  pageContent.value = details.content || "";

  if (!/^https?:\/\//i.test(url)) {
    pageState.textContent = "此页面不可剪藏";
    setStatus("浏览器内置页面和商店页面无法保存，请切换到普通网页");
    saveButton.disabled = true;
    return;
  }

  pageState.textContent = details.content === undefined
    ? "无法读取网页正文"
    : details.content
      ? "已提取网页正文"
      : "未找到网页正文";
  saveButton.disabled = false;
  if (details.content === undefined) {
    setStatus("当前页面无法读取网页正文，可手动填写后保存");
  } else if (!details.content) {
    setStatus("当前页面没有可提取的正文，可手动填写后保存");
  }
}

async function savePage(confirmed = false) {
  if (!activePage?.url || saveBusy) return;
  if (confirmed && !pendingConfirmedPayload) return;
  if (!confirmed) clearSimilarWarning();
  const payload = confirmed
    ? { ...pendingConfirmedPayload, confirmed: true }
    : {
        url: activePage.url,
        title: activePage.title,
        tags: selectedTags(),
        content: pageContent.value,
        source_type: "web",
        send_to_inbox: true,
        collection_id: collectionSelect.value ? Number(collectionSelect.value) : null,
      };
  saveBusy = true;
  const controls = [pageContent, tagsInput, collectionSelect, serverUrlInput, refreshButton];
  const disabledStates = controls.map((control) => control.disabled);
  controls.forEach((control) => { control.disabled = true; });
  saveButton.disabled = true;
  confirmSimilarButton.disabled = true;
  saveButton.textContent = confirmed ? "正在确认并保存" : "正在保存";
  savedResult.hidden = true;
  setStatus("");

  try {
    const clip = await apiRequest("/api/clips", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }, true);
    await chrome.storage.local.set({ collectionId: payload.collection_id ? String(payload.collection_id) : "" });
    const server = serverOrigin();
    openClipLink.href = `${server.origin}/?clip=${encodeURIComponent(clip.id)}`;
    savedResult.hidden = false;
    clearSimilarWarning();
    setStatus(payload.collection_id ? "已保存到收件箱并加入所选收藏集" : "已保存到收件箱");
  } catch (error) {
    if (error.status === 409 && error.detail?.code === "similar_clips") {
      renderSimilarWarning(error.detail, payload);
      setStatus("");
    } else {
      setStatus(error.message);
    }
  } finally {
    saveBusy = false;
    controls.forEach((control, index) => { control.disabled = disabledStates[index]; });
    saveButton.disabled = !activePage?.url || !/^https?:\/\//i.test(activePage.url);
    confirmSimilarButton.disabled = false;
    saveButton.textContent = "保存网页";
  }
}

serverUrlInput.addEventListener("change", async () => {
  try {
    const server = serverOrigin();
    await chrome.storage.local.set({ serverUrl: server.origin });
  } catch (error) {
    setStatus(error.message);
  }
});

refreshButton.addEventListener("click", () => loadCollections(true));
collectionSelect.addEventListener("change", () => {
  chrome.storage.local.set({ collectionId: collectionSelect.value });
});
saveButton.addEventListener("click", () => savePage());
confirmSimilarButton.addEventListener("click", () => savePage(true));
pageContent.addEventListener("input", invalidateSimilarWarning);
tagsInput.addEventListener("input", invalidateSimilarWarning);
collectionSelect.addEventListener("change", invalidateSimilarWarning);
serverUrlInput.addEventListener("input", invalidateSimilarWarning);
openClipLink.addEventListener("click", (event) => {
  if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  event.preventDefault();
  chrome.tabs.create({ url: openClipLink.href }, () => {
    if (chrome.runtime.lastError) setStatus(chrome.runtime.lastError.message);
  });
});

async function initialize() {
  const { serverUrl } = await chrome.storage.local.get("serverUrl");
  serverUrlInput.value = serverUrl || DEFAULT_SERVER_URL;
  await readActivePage();
  await loadCollections();
}

initialize();
