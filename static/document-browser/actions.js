import { $ } from "../ui.js";
import { showDetails } from "./details.js";

async function copyFile(ctx, file) {
  const revision = ctx.state.generation;
  const copied = await ctx.deps.api(`/files/${file.id}/copy`, { method: "POST" });
  if (revision === ctx.state.generation) {
    clearTimeout(ctx.state.searchTimer);
    ctx.state.page = 1;
    $("document-search").value = $("caller-search").value = "";
    $("document-sort").value = "saved";
    ctx.groups.select(copied.clientId);
    try {
      await ctx.listing.load();
    } catch {
      ctx.deps.notice(`已创建「${copied.name}」，列表刷新失败，请重试加载列表。`);
      return;
    }
  }
  ctx.deps.notice(`已创建「${copied.name}」，可独立编辑。`, "success");
}

export function renderActions(ctx, file) {
  const actions = document.createElement("div");
  actions.className = "document-actions";
  if (ctx.state.deleted) {
    actions.append(
      ctx.listing.action("详情", () => showDetails(ctx, file)),
      ctx.listing.action("恢复", () => ctx.bulk.run("restore", [file])),
      ctx.listing.action("永久删除", () => ctx.bulk.run("purge", [file]), true),
    );
  } else {
    actions.append(ctx.listing.action("预览", () => ctx.deps.onOpen(file, "view")));
    if (file.nas) return actions;
    const copy = ctx.listing.action("创建副本", async () => {
      copy.textContent = "创建中…";
      try { await copyFile(ctx, file); }
      finally { copy.textContent = "创建副本"; }
    });
    copy.title = "复制最近已保存的内容，副本归入本地文稿";
    actions.append(fileMenu(file.name,
      ctx.listing.action("详情", () => showDetails(ctx, file)),
      copy,
      ctx.listing.action("重命名", () => ctx.history.rename(file)),
      ctx.listing.action("移入回收站", () => ctx.bulk.run("trash", [file]), true),
    ));

  }
  return actions;
}

export function fileMenu(name, ...items) {
  const more = document.createElement("details");
  more.className = "file-menu";
  more.name = "file-actions";
  const toggle = document.createElement("summary");
  toggle.textContent = "•••";
  toggle.setAttribute("aria-label", "更多操作 · " + name);
  toggle.title = "更多操作";
  const menu = document.createElement("div");
  menu.className = "menu";
  more.ontoggle = () => {
    if (!more.open) return;
    const row = toggle.getBoundingClientRect();
    const bounds = $("document-browser").getBoundingClientRect();
    const height = menu.offsetHeight + 5;
    menu.classList.toggle("above", row.bottom + height > bounds.bottom && row.top - height >= bounds.top);
  };
  menu.onclick = () => { more.open = false; };
  menu.append(...items);
  more.append(toggle, menu);
  return more;
}
