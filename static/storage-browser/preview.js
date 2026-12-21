import { json } from "../ui.js";
import { downloadBlob } from "../ui.js";
import { formatBytes, formatDateTime, readJson } from "../ui.js";
import { $, base, imageTypes, fileType } from "./common.js";

async function raw(ctx, object, signal) {
  const response = await fetch(`/api/v1${base}/object/download`, {
    ...json({ ...ctx.state.config, name: object.name }),
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${ctx.deps.getToken()}`,
    },
    signal,
  });
  if (!response.ok) {
    const result = await readJson(response);
    throw new Error(ctx.deps.errors[result.error] || "读取失败");
  }
  return response.blob();
}

async function thumbnail(ctx, object, target, currentGeneration) {
  try {
    const blob = await raw(ctx, object);
    if (currentGeneration !== ctx.state.generation || !target.isConnected)
      return;
    const url = URL.createObjectURL(
      new Blob([blob], {
        type: imageTypes[object.name.split(".").pop().toLowerCase()],
      }),
    );
    ctx.state.thumbnails.add(url);
    const image = document.createElement("img");
    image.alt = "";
    image.src = url;
    target.replaceChildren(image);
  } catch {
    /* Keep the file icon when a thumbnail is unavailable. */
  }
}

async function download(ctx, object) {
  try {
    const blob = await raw(ctx, object);
    downloadBlob(
      blob,
      object.displayName || object.name.split("/").pop(),
    );
  } catch (issue) {
    ctx.navigation.error(issue);
  }
}

async function select(ctx, object) {
  if (!ctx.state.config) return;
  const releasing = ctx.navigation.releasePreview();
  const currentPreview = ctx.state.previewGeneration;
  await releasing;
  if (currentPreview !== ctx.state.previewGeneration) return;
  ctx.state.selected = object;
  $("storage-preview-title").textContent =
    object.displayName || object.name.split("/").pop();
  $("storage-preview-meta").textContent =
    `${object.versionLabel ? object.versionLabel + " · " : ""}${formatBytes(object.size)} · ${formatDateTime(object.updatedAt)}`;
  $("storage-preview-path").textContent =
    `${ctx.state.config.bucket}/${ctx.state.config.prefix ? ctx.state.config.prefix + "/" : ""}${object.name}`;
  [
    "storage-preview-download",
    "storage-preview-delete",
    "storage-preview-expand",
    "storage-preview-close",
    "storage-preview-path",
  ].forEach((id) => ($(id).hidden = false));
  $("storage-preview-delete").hidden = Boolean(object.protected);
  $("storage-preview-body").append(
    ctx.navigation.emptyPreview("正在加载"),
  );
  ctx.listing.render();
  const type = fileType(object.name);
  try {
    if (["ppt", "docx", "xlsx"].includes(type)) {
      await previewDocument(ctx, object, currentPreview);
    } else if (["image", "pdf", "text"].includes(type)) {
      await previewMedia(ctx, object, type, currentPreview);
    } else
      $("storage-preview-body").replaceChildren(
        ctx.navigation.emptyPreview("暂不支持此格式"),
      );
  } catch (issue) {
    if (
      currentPreview === ctx.state.previewGeneration &&
      issue.name !== "AbortError"
    )
      $("storage-preview-body").replaceChildren(
        ctx.navigation.emptyPreview(issue.message),
      );
  }
}

function closeSelection(ctx) {
  ctx.navigation.releasePreview();
  ctx.state.selected = null;
  $("storage-preview-title").textContent = "预览";
  $("storage-preview-meta").textContent = "";
  $("storage-preview-body").append(ctx.navigation.emptyPreview());
  [
    "storage-preview-download",
    "storage-preview-delete",
    "storage-preview-expand",
    "storage-preview-close",
    "storage-preview-path",
  ].forEach((id) => ($(id).hidden = true));
  $("storage-preview-body")
    .closest(".storage-browser")
    .classList.remove("preview-expanded");
  document.body.classList.remove("storage-preview-open");
  ctx.listing.render();
}

export function createController(ctx) {
  return {
    thumbnail: thumbnail.bind(null, ctx),
    download: download.bind(null, ctx),
    select: select.bind(null, ctx),
    closeSelection: closeSelection.bind(null, ctx),
  };
}

async function previewDocument(ctx, object, currentPreview) {
  const result = await ctx.deps.api(
    `${base}/object/preview`,
    json({ ...ctx.state.config, name: object.name }),
  );
  if (currentPreview !== ctx.state.previewGeneration) {
    ctx.deps
      .api(`${base}/preview/${result.fileId}`, { method: "DELETE" })
      .catch(() => {});
    return;
  }
  ctx.state.previewFileId = result.fileId;
  const frame = document.createElement("iframe");
  frame.title = `预览 ${object.displayName || object.name}`;
  const url = new URL(result.url);
  url.searchParams.set("storagePreview", "1");
  frame.src = url.href;
  frame.setAttribute("allow", "fullscreen");
  $("storage-preview-body").replaceChildren(frame);
}
async function previewMedia(ctx, object, type, currentPreview) {
  if (type === "text" && object.size > 2 * 1024 ** 2)
    throw new Error("文本超过预览大小限制");
  ctx.state.previewAbort = new AbortController();
  const blob = await raw(ctx, object, ctx.state.previewAbort.signal);
  if (currentPreview !== ctx.state.previewGeneration) return;
  if (type === "text") {
    const pre = document.createElement("pre");
    pre.textContent = await blob.text();
    if (currentPreview === ctx.state.previewGeneration)
      $("storage-preview-body").replaceChildren(pre);
  } else {
    const mime =
      type === "pdf"
        ? "application/pdf"
        : imageTypes[object.name.split(".").pop().toLowerCase()];
    if (type === "pdf" && (await blob.slice(0, 5).text()) !== "%PDF-")
      throw new Error("PDF 文件无法预览");
    if (currentPreview !== ctx.state.previewGeneration) return;
    ctx.state.previewUrl = URL.createObjectURL(
      new Blob([blob], { type: mime }),
    );
    const element = document.createElement(
      type === "image" ? "img" : "iframe",
    );
    element.src = ctx.state.previewUrl;
    element.setAttribute(
      type === "image" ? "alt" : "title",
      object.displayName || object.name,
    );
    if (type === "image")
      element.onerror = () => {
        if (currentPreview === ctx.state.previewGeneration)
          $("storage-preview-body").replaceChildren(
            ctx.navigation.emptyPreview("图片无法预览"),
          );
      };
    $("storage-preview-body").replaceChildren(element);
  }
}
