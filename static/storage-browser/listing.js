import { json } from "../ui.js";
import { formatBytes, formatDateTime } from "../ui.js";
import { $, base, fileType, icon, action } from "./common.js";

function renderPath(ctx) {
  const path = $("storage-breadcrumb");
  path.replaceChildren();
  path.append(
    action(
      ctx.state.config?.prefix || ctx.state.config?.bucket || "文件",
      () => ctx.navigation.navigate(""),
    ),
  );
  let current = "";
  for (const part of ctx.state.directory.split("/").filter(Boolean)) {
    const separator = document.createElement("span");
    separator.textContent = "/";
    current += `${part}/`;
    const destination = current;
    path.append(
      separator,
      action(part, () => ctx.navigation.navigate(destination)),
    );
  }
  const rail = $("storage-folders");
  rail.replaceChildren();
  const root = action(
    "全部文件",
    () => ctx.navigation.navigate(""),
    "storage-folder",
  );
  root.prepend(icon("folder"));
  rail.append(root);
  if (ctx.state.directory)
    rail.append(
      action(
        "上一级",
        () =>
          ctx.navigation.navigate(
            ctx.state.directory.split("/").slice(0, -2).join("/") +
              (ctx.state.directory.split("/").length > 2 ? "/" : ""),
          ),
        "storage-folder",
      ),
    );
  for (const folder of ctx.state.folders) {
    const control = action(
      folder.slice(ctx.state.directory.length).replace(/\/$/, ""),
      () => ctx.navigation.navigate(folder),
      "storage-folder",
    );
    control.prepend(icon("folder"));
    rail.append(control);
  }
}

function render(ctx) {
  ctx.state.thumbnails.forEach((url) => URL.revokeObjectURL(url));
  ctx.state.thumbnails.clear();
  renderPath(ctx);
  const list = $("storage-object-list");
  list.replaceChildren();
  list.classList.toggle("grid-view", ctx.state.view === "grid");
  $("storage-metric-files").textContent = ctx.state.config
    ? String(ctx.state.objects.length)
    : "—";
  $("storage-metric-folders").textContent = ctx.state.config
    ? String(ctx.state.folders.length)
    : "—";
  $("storage-metric-size").textContent = ctx.state.config
    ? formatBytes(
        ctx.state.objects.reduce((sum, item) => sum + item.size, 0),
      )
    : "—";
  for (const object of ctx.navigation.visibleObjects())
    list.append(renderObject(ctx, object));
  if (!ctx.navigation.visibleObjects().length) {
    const empty = document.createElement("p");
    empty.className = "storage-empty";
    empty.textContent = ctx.state.config ? "暂无文件" : "未连接";
    list.append(empty);
  }
  ctx.navigation.controls();
}

async function load(ctx, resetPage = false) {
  if (!ctx.state.config) return;
  if (resetPage) {
    ctx.state.pages = [""];
    ctx.state.page = 0;
    ctx.state.marked.clear();
  }
  const requestConfig = { ...ctx.state.config };
  const requestGeneration = ++ctx.state.generation;
  ctx.state.busy = true;
  ctx.navigation.controls();
  $("storage-browser-error").hidden = true;
  $("storage-browser-status").textContent = "读取中";
  try {
    const result = await ctx.deps.api(
      `${base}/objects`,
      json({
        ...requestConfig,
        directory: ctx.state.directory,
        search: $("storage-search").value,
        cursor: ctx.state.pages[ctx.state.page],
      }),
    );
    if (requestGeneration !== ctx.state.generation) return;
    ctx.state.objects = result.objects;
    ctx.state.folders = result.folders || [];
    ctx.state.nextCursor = result.nextCursor;
    $("storage-browser-location").textContent =
      `${ctx.state.config.bucket} / ${ctx.state.config.prefix || ""}`;
    $("storage-browser-status").textContent = "已连接";
    $("storage-browser-status").classList.remove("disabled");
    $("storage-page-info").textContent = `第 ${ctx.state.page + 1} 页`;
    ctx.listing.render();
    if (
      ctx.state.selected &&
      !ctx.state.objects.some(
        (item) => item.name === ctx.state.selected.name,
      )
    )
      ctx.preview.closeSelection();
  } catch (issue) {
    if (requestGeneration === ctx.state.generation) {
      ctx.state.nextCursor = "";
      ctx.navigation.error(issue);
      $("storage-browser-status").textContent = "读取失败";
      $("storage-browser-status").classList.add("disabled");
    }
  } finally {
    if (requestGeneration === ctx.state.generation) {
      ctx.state.busy = false;
      ctx.navigation.controls();
    }
  }
}

export function createController(ctx) {
  return {
    render: render.bind(null, ctx),
    load: load.bind(null, ctx),
  };
}

function renderObject(ctx, object) {
  const type = fileType(object.name);
  const row = document.createElement("div");
  row.className = "storage-object";
  row.dataset.type = type;
  row.classList.toggle(
    "selected",
    ctx.state.selected?.name === object.name,
  );
  const check = document.createElement("input");
  check.type = "checkbox";
  check.disabled = Boolean(object.protected);
  check.checked = ctx.state.marked.has(object.name);
  check.setAttribute(
    "aria-label",
    `选择 ${object.displayName || object.name}`,
  );
  check.onchange = () => {
    check.checked
      ? ctx.state.marked.add(object.name)
      : ctx.state.marked.delete(object.name);
    ctx.navigation.controls();
  };
  const open = document.createElement("button");
  open.type = "button";
  open.className = "storage-object-open";
  const symbol = document.createElement("span");
  symbol.className = `storage-file-symbol type-${type}`;
  symbol.append(
    icon(
      type === "xlsx"
        ? "file-grid"
        : type === "ppt"
          ? "presentation"
          : type === "image"
            ? "file-image"
            : "file-text",
    ),
  );
  const identity = document.createElement("span");
  identity.className = "storage-object-identity";
  const title = document.createElement("strong");
  title.textContent =
    object.displayName || object.name.slice(ctx.state.directory.length);
  title.title = title.textContent;
  const detail = document.createElement("small");
  detail.textContent =
    object.versionLabel || object.name.split(".").pop().toUpperCase();
  identity.append(title, detail);
  open.append(symbol, identity);
  open.onclick = () => ctx.preview.select(object);
  const metadata = document.createElement("span");
  metadata.className = "storage-object-meta";
  const size = document.createElement("span");
  size.textContent = formatBytes(object.size);
  const time = document.createElement("small");
  time.textContent = formatDateTime(object.updatedAt);
  metadata.append(size, time);
  const menu = document.createElement("div");
  menu.className = "storage-object-actions";
  menu.append(
    action("下载", () => ctx.preview.download(object)),
    ...(object.protected ? [] : [action(
      "删除",
      () => ctx.deletion.confirmDelete([object]),
      "text-button danger",
    )]),
  );
  row.append(check, open, metadata, menu);

  if (
    ctx.state.view === "grid" &&
    type === "image" &&
    object.size <= 2 * 1024 ** 2
  )
    ctx.preview.thumbnail(object, symbol, ctx.state.generation);
  return row;
}
