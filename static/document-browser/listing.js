import { renderCard } from "./cards.js";
import { $, json } from "../ui.js";

function action(ctx, label, callback, danger = false) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = `text-button${danger ? " danger" : ""}`;
  button.textContent = label;
  button.onclick = async () => {
    button.disabled = true;
    try {
      await callback();
    } catch (error) {
      ctx.deps.notice(error.message);
    } finally {
      button.disabled = false;
    }
  };
  return button;
}

function confirm(ctx, title, description, destructive = false) {
  const dialog = $("file-action-dialog");
  $("file-action-title").textContent = title;
  $("file-action-description").textContent = description;
  $("file-action-confirm").textContent = title;
  $("file-action-confirm").className = destructive ? "destructive" : "primary";
  dialog.returnValue = "";
  return new Promise((resolve) => {
    dialog.addEventListener(
      "close",
      () => resolve(dialog.returnValue === "confirm"),
      { once: true },
    );
    dialog.showModal();
  });
}

async function load(ctx, preserveResult = false) {
  const revision = ++ctx.state.generation;
  ctx.state.items = [];
  ctx.bulk?.clear(!preserveResult);
  const pageSize = ctx.deps.section === "home" ? 6 : 20;
  let pageLimit = pageSize;
  const recent = $("document-sort").value === "recent";
  const ids = recent && !ctx.state.clientId ? ctx.deps.recent() : [];
  const query = new URLSearchParams({
    page: ctx.state.page,
    pageSize,
    deleted: ctx.state.deleted,
    search: $("document-search").value,
    clientId: ctx.state.clientId,
    sort: recent ? "saved" : $("document-sort").value,
  });
  if (ctx.deps.format) query.set("format", ctx.deps.format);
  $("document-results").setAttribute("aria-busy", "true");
  $("document-results").inert = true;
  $("document-results").replaceChildren();
  $("document-prev").disabled = $("document-next").disabled = true;
  $("document-pagination").hidden = true;
  ctx.groups.render();
  try {
    const [result, { groups }, used] = await Promise.all([
      ctx.deps.api(`/files?${query}`),
      ctx.deps.api(ctx.groups.path),
      ids.length ? ctx.deps.api("/admin/recent", json(ids)) : [],
    ]);
    if (revision !== ctx.state.generation) return null;
    if (!result.items.length && ctx.state.page > 1) {
      ctx.state.page--;
      return ctx.listing.load(preserveResult);
    }
    if (used.length && recent) {
      if (!$("document-search").value) {
        result.items = used;
        result.total = used.length;
        pageLimit = 20;
      } else if (ctx.state.page === 1) {
        const query = $("document-search").value.toLowerCase();
        const matches = used.filter(f => f.nas && f.name.toLowerCase().includes(query));
        result.items.unshift(...matches);
      }
    }
    ctx.groups.update(groups);
    render(ctx, result, pageLimit);
    ctx.deps.onList(result.items, result.total);
    return result;
  } catch (error) {
    if (revision !== ctx.state.generation) return null;
    $("browser-total").textContent = "";
    $("document-page").textContent = "";
    const retry = ctx.listing.action("加载失败，点击重试", async () => {
      await ctx.listing.load();
      ctx.deps.notice();
    });
    retry.classList.add("document-no-results");
    $("document-results").replaceChildren(retry);
    ctx.deps.onList([], 0);
    throw error;
  } finally {
    if (revision === ctx.state.generation) {
      $("document-results").setAttribute("aria-busy", "false");
      $("document-results").inert = false;
    }
  }
}

function render(ctx, result, pageSize) {
  $("browser-total").textContent = `${$("document-search").value ? "找到 " : ""}${result.total} 份`;
  $("trash-nav").setAttribute("aria-current", String(ctx.state.deleted));
  $("document-sort").hidden = ctx.state.deleted;
  $("trash-sort-label").hidden = !ctx.state.deleted;
  ctx.state.trashRetentionDays = result.trashRetentionDays;
  ctx.state.items = result.items;
  $("trash-policy").hidden = !ctx.state.deleted;
  $("trash-policy").textContent = `删除后保留 ${result.trashRetentionDays ?? "设置指定的"} 天，到期自动清理。恢复后回到原来源，旧访问授权不会恢复。`;
  $("document-pagination").hidden = result.total <= pageSize;
  const container = $("document-results");
  container.replaceChildren();
  for (const file of result.items) container.append(renderCard(ctx, file));
  if (!result.items.length) renderEmpty(ctx, container);
  $("document-page").textContent =
    `${ctx.state.page} / ${Math.max(1, Math.ceil(result.total / pageSize))}`;
  $("document-prev").disabled = ctx.state.page === 1;
  $("document-next").disabled = ctx.state.page * pageSize >= result.total;
  ctx.bulk?.update();
}

function renderEmpty(ctx, container) {
  const searching = !!$("document-search").value;
  const home = ctx.deps.section === "home";
  const empty = document.createElement("div");
  empty.className = "document-no-results";
  const message = document.createElement("p");
  message.textContent = searching ? "当前范围没有匹配的文稿。"
    : ctx.state.deleted ? (ctx.state.clientId ? "此来源没有已删除文稿。" : "回收站为空。")
      : home ? "暂无文件，选择上方应用新建，或上传已有文件。"
        : ctx.state.clientId ? "此来源暂无文稿。" : "暂无文件";
  empty.append(message);
  if (searching) empty.append(ctx.listing.action("清除搜索", () => {
    clearTimeout(ctx.state.searchTimer);
    $("document-search").value = "";
    ctx.state.page = 1;
    return ctx.listing.load();
  }));
  else if (ctx.state.clientId) empty.append(ctx.listing.action("查看全部来源", () =>
    ctx.deps.onNavigate("", ctx.state.deleted)));
  container.append(empty);
}

export function createController(ctx) {
  return {
    action: action.bind(null, ctx),
    confirm: confirm.bind(null, ctx),
    load: load.bind(null, ctx),
  };
}
