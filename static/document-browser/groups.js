import { $ } from "../ui.js";

const storageKey = "nexus-document-group";

function remember(ctx, clientId) {
  try {
    sessionStorage.setItem(storageKey + (ctx.deps.format || ""), clientId);
  } catch {
    // Navigation still works when browser storage is unavailable.
  }
}

function groupButton(ctx, group) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "caller-group library-link";
  button.dataset.clientId = group.id;
  button.title = `${group.name} · ${group.id}`;
  button.setAttribute("aria-current", String(ctx.state.clientId === group.id));
  const label = document.createElement("span");
  label.className = "caller-label";
  const name = document.createElement("span");
  name.textContent = group.local ? "本地文稿" : group.name;
  const id = document.createElement("small");
  id.textContent = group.id;
  label.append(name, id);
  const count = document.createElement("span");
  count.className = "caller-count";
  count.textContent = group[ctx.state.deleted ? "deleted" : "active"];
  count.title = ctx.state.deleted ? "回收站文稿数" : "正常文稿数";
  button.append(label, count);
  button.onclick = () => ctx.deps.onNavigate(group.id, ctx.state.deleted);
  return button;
}

function render(ctx) {
  const query = $("caller-search").value.trim().toLocaleLowerCase();
  const container = $("caller-groups");
  const scrollTop = container.scrollTop;
  const focused = document.activeElement?.dataset?.clientId;
  const buttons = [];
  for (const group of ctx.state.groups) {
    const label = `${group.local ? "本地文稿" : ""} ${group.name} ${group.id}`;
    if (label.toLocaleLowerCase().includes(query))
      buttons.push(groupButton(ctx, group));
  }
  container.replaceChildren(...buttons);
  container.scrollTop = scrollTop;
  buttons.find((button) => button.dataset.clientId === focused)?.focus({ preventScroll: true });
  $("caller-no-results").hidden = container.childElementCount > 0;
  renderScope(ctx);
}

function renderScope(ctx) {
  const deleted = ctx.state.deleted;
  const total = (key) => ctx.state.groups.reduce((sum, group) => sum + group[key], 0);
  const home = ctx.deps.section === "home";
  $("source-all").hidden = home || (!ctx.state.clientId &&
    ctx.state.groups.filter(g => g[deleted ? "deleted" : "active"]).length < 2);
  const format = ctx.deps.format?.toUpperCase();
  $("documents-nav").setAttribute("aria-current", String(!home && ctx.deps.section !== "nas" && !format && !deleted));
  $("trash-nav").setAttribute("aria-current", String(deleted));
  $("all-file-count").textContent = total("active");
  $("trash-file-count").textContent = total("deleted");
  $("source-file-count").textContent = total(deleted ? "deleted" : "active");
  $("source-all").setAttribute("aria-current", String(!ctx.state.clientId));
  $("caller-heading").textContent = deleted ? "回收站来源" : "文稿来源";
  const current = ctx.state.groups.find((group) => group.id === ctx.state.clientId);
  const name = current ? (current.local ? "本地文稿" : current.name) : "全部来源";
  const title = $("document-search").value ? "搜索结果" :
    $("document-sort")?.value === "recent" ? "最近使用" :
    $("document-sort")?.value === "name" ? "按名称排列" :
      $("document-sort")?.value === "created" ? "最近上传" : "最近保存";
  $("browser-title").textContent = home ? title : deleted ? "回收站" :
    format ? format + " 文件" : "全部文档";
  $("browser-scope").textContent = `${name} · ${deleted ? "已删除文稿" : "不含回收站"}`;
  const search = deleted ? "搜索回收站" : format ? "搜索 " + format + " 文件" : home && $("document-sort")?.value === "recent" ? "搜索工作台和最近使用的 NAS 文件" : "搜索工作台文档";
  $("document-search").placeholder = current ? `${search} · ${name}` : search;
  $("document-search").setAttribute("aria-label", $("document-search").placeholder);
  $("library-scope").textContent = current ? name : "全部文稿";
}

export function createController(ctx) {
  $("source-all").onclick = () => ctx.deps.onNavigate("", ctx.state.deleted);
  $("caller-search").oninput = () => render(ctx);
  return {
    render: () => render(ctx),
    path: "/admin/document-groups" + (ctx.deps.format ? "?format=" + ctx.deps.format : ""),
    async initialize() {
      if (ctx.deps.section === "home" || ctx.state.deleted) return;
      let saved = ctx.deps.source;
      try {
        saved ??= sessionStorage.getItem(storageKey + (ctx.deps.format || ""));
      } catch {
        return;
      }
      if (ctx.deps.source != null) remember(ctx, saved);
      if (saved) {
        const { groups } = await ctx.deps.api(this.path);
        if (groups.some((group) => group.id === saved)) ctx.state.clientId = saved;
        this.update(groups);
      }
      render(ctx);
    },
    update(groups) {
      ctx.state.groups = [...groups].sort((a, b) => Number(!!b.local) - Number(!!a.local));
      render(ctx);
    },
    select(clientId) {
      ctx.state.clientId = clientId;
      if (!ctx.state.deleted && ctx.deps.section !== "home") remember(ctx, clientId);
      render(ctx);
    },
  };
}
