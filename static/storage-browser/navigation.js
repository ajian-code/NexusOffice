import { $, base, fileType, icon } from "./common.js";

function error(ctx, error) {
  $("storage-browser-error").textContent = error.message;
  $("storage-browser-error").hidden = false;
}

function controls(ctx) {
  $("storage-search").disabled = !ctx.state.config;
  ["storage-refresh", "storage-upload"].forEach(
    (id) => ($(id).disabled = !ctx.state.config || ctx.state.busy),
  );
  const managed = `${ctx.state.config?.prefix || ""}/${ctx.state.directory}`.split("/").includes("documents");
  $("storage-upload").disabled ||= managed;
  $("storage-upload").title = managed ? "系统文稿目录由程序维护" : "上传文件";
  $("storage-previous").disabled =
    !ctx.state.config || ctx.state.busy || ctx.state.page === 0;
  $("storage-next").disabled =
    !ctx.state.config || ctx.state.busy || !ctx.state.nextCursor;
  $("storage-delete-selected").hidden = ctx.state.marked.size === 0;
  $("storage-delete-selected").textContent =
    `删除所选 (${ctx.state.marked.size})`;
  $("storage-delete-selected").disabled = ctx.state.busy;
  const selectable = ctx.navigation.visibleObjects().filter((item) => !item.protected);
  $("storage-select-all").checked = selectable.length > 0 &&
    selectable.every((item) => ctx.state.marked.has(item.name));
  $("storage-select-all").disabled = !ctx.state.config || ctx.state.busy || !selectable.length;
}

async function releasePreview(ctx, keepalive = false) {
  ctx.state.previewGeneration++;
  ctx.state.previewAbort?.abort();
  ctx.state.previewAbort = null;
  if (ctx.state.previewUrl) URL.revokeObjectURL(ctx.state.previewUrl);
  ctx.state.previewUrl = null;
  $("storage-preview-body").replaceChildren();
  const id = ctx.state.previewFileId;
  ctx.state.previewFileId = null;
  if (id && ctx.deps.getToken()) {
    await fetch(`/api/v1${base}/preview/${id}`, {
      method: "DELETE",
      headers: { Authorization: `Bearer ${ctx.deps.getToken()}` },
      keepalive,
    }).catch(() => {});
  }
}

function reset(ctx) {
  ctx.navigation.releasePreview();
  ctx.state.config = null;
  ctx.state.generation++;
  ctx.state.busy = false;
  ctx.state.directory = "";
  ctx.state.objects = [];
  ctx.state.folders = [];
  ctx.state.pages = [""];
  ctx.state.page = 0;
  ctx.state.nextCursor = "";
  ctx.state.marked.clear();
  ctx.state.selected = null;
  $("storage-browser-status").textContent = "未连接";
  $("storage-browser-status").classList.add("disabled");
  $("storage-browser-location").textContent = "—";
  $("storage-search").value = "";
  $("storage-page-info").textContent = "";
  $("storage-browser-error").hidden = true;
  $("storage-preview-title").textContent = "预览";
  $("storage-preview-meta").textContent = "";
  [
    "storage-preview-download",
    "storage-preview-delete",
    "storage-preview-expand",
    "storage-preview-close",
    "storage-preview-path",
  ].forEach((id) => ($(id).hidden = true));
  $("storage-preview-body").append(ctx.navigation.emptyPreview());
  $("storage-browser-status")
    .closest(".storage-browser")
    .classList.remove("preview-expanded");
  document.body.classList.remove("storage-preview-open");
  ctx.listing.render();
  ctx.navigation.controls();
}

function emptyPreview(ctx, text = "选择文件") {
  const element = document.createElement("div");
  element.className = "storage-preview-empty";
  element.append(icon("eye"));
  const label = document.createElement("span");
  label.textContent = text;
  element.append(label);
  return element;
}

function visibleObjects(ctx) {
  const type = $("storage-type").value;
  const list = ctx.state.objects.filter(
    (item) => type === "all" || fileType(item.name) === type,
  );
  const sort = $("storage-sort").value;
  return list.sort((a, b) =>
    sort === "size"
      ? b.size - a.size
      : sort === "newest"
        ? new Date(b.updatedAt) - new Date(a.updatedAt)
        : (a.displayName || a.name).localeCompare(
            b.displayName || b.name,
            "zh-CN",
          ),
  );
}

function navigate(ctx, value) {
  if (!ctx.state.config) return;
  ctx.preview.closeSelection();
  ctx.state.directory = value;
  $("storage-search").value = "";
  ctx.listing.load(true);
}

export function createController(ctx) {
  return {
    error: error.bind(null, ctx),
    controls: controls.bind(null, ctx),
    releasePreview: releasePreview.bind(null, ctx),
    reset: reset.bind(null, ctx),
    emptyPreview: emptyPreview.bind(null, ctx),
    visibleObjects: visibleObjects.bind(null, ctx),
    navigate: navigate.bind(null, ctx),
  };
}
