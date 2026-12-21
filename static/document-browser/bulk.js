import { $, textElement } from "../ui.js";
import { runOperations } from "./operations.js";

const labels = { trash: "移入回收站", restore: "恢复", purge: "永久删除" };

function description(ctx, kind, files) {
  const names = files.map((file) => `• ${file.name}（${file.clientId} / ${file.externalId || file.id}）`).join("\n");
  const impact = kind === "trash"
    ? `文稿将从正常列表移除，原访问授权失效；正在编辑的文稿会跳过。回收站保留 ${ctx.state.trashRetentionDays ?? "设置指定的"} 天，可恢复文稿，但不会恢复旧授权。外部业务系统原文件不会被删除。`
    : kind === "purge"
      ? "将永久删除这些记录及托管内容和历史版本，无法恢复。外部业务系统原文件不会被删除。"
      : "恢复文稿后需要重新打开或申请授权，旧的分享和编辑授权不会恢复。";
  return `共 ${files.length} 份文稿\n${names}\n\n${impact}`;
}

function lockControls() {
  const nodes = [...document.querySelectorAll(
    "#document-browser button, #document-browser input, #document-browser select, #library button, #caller-search, #workspace-navigation button",
  )];
  $("library").inert = true;
  const disabled = nodes.map((node) => node.disabled);
  nodes.forEach((node) => { node.disabled = true; });
  return (refreshed) => {
    $("library").inert = false;
    nodes.forEach((node, index) => {
      if (!refreshed || !["document-prev", "document-next"].includes(node.id)) node.disabled = disabled[index];
    });
  };
}

function showResult(ctx, run, kind, result, refreshError) {
  const panel = $("document-operation-result");
  panel.hidden = false;
  panel.dataset.kind = result.failed.length || result.skipped.length || refreshError ? "warning" : "success";
  $("document-operation-status").textContent =
    `${labels[kind]}：成功 ${result.succeeded.length} 份，失败 ${result.failed.length} 份，跳过 ${result.skipped.length} 份。${refreshError ? "列表刷新失败，请刷新核对。" : ""}`;
  const errors = [...result.failed, ...result.skipped];
  $("document-operation-errors").replaceChildren(...errors.map(({ file, message }) =>
    textElement("li", `${file.name}（${file.externalId || file.id}）：${message}`)));
  const retry = $("document-operation-retry");
  retry.hidden = !errors.length;
  retry.onclick = () => run(kind, errors.map(({ file }) => file));
  const undo = $("document-operation-undo");
  undo.hidden = kind !== "trash" || !result.succeeded.length;
  undo.onclick = () => run("restore", result.succeeded);
  const view = $("document-operation-view");
  view.hidden = kind !== "restore" || !result.succeeded.length;
  const owners = new Set(result.succeeded.map((file) => file.clientId));
  view.textContent = owners.size === 1 ? "返回来源文稿" : "查看全部文档";
  view.onclick = () => ctx.deps.onNavigate(owners.size === 1 ? [...owners][0] : "", false);
  $("document-operation-errors").hidden = !errors.length;
  $("document-operation-refresh").hidden = !refreshError;
  $("document-operation-refresh").onclick = () => ctx.listing.load(true).catch((error) => ctx.deps.notice(error.message));
}

export function createController(ctx) {
  const selected = new Map(), boxes = new Map();
  let busy = false;
  function update() {
    const items = ctx.state.items || [];
    $("document-selected").textContent = selected.size ? `已选 ${selected.size} 份（仅当前页）` : "选择文稿以批量操作";
    $("document-bulk-bar").hidden = !items.length || ctx.deps.section === "home";
    $("document-selection-hint").hidden = !selected.size;
    $("document-selection-clear").hidden = !selected.size;
    $("document-select-all").checked = !!items.length && selected.size === items.length;
    $("document-select-all").indeterminate = selected.size > 0 && selected.size < items.length;
    $("document-select-all").disabled = busy || !items.length;
    $("document-selection-clear").disabled = busy || !selected.size;
    for (const kind of Object.keys(labels)) {
      const button = $(`document-bulk-${kind}`);
      button.hidden = !selected.size || (kind === "trash" ? ctx.state.deleted : !ctx.state.deleted);
      button.disabled = busy || !selected.size;
    }
    for (const [id, box] of boxes) { box.checked = selected.has(id); box.disabled = busy; }
  }
  function clear(clearResult = true) {
    for (const box of boxes.values()) box.checked = false;
    selected.clear();
    boxes.clear();
    if (clearResult) $("document-operation-result").hidden = true;
    update();
  }
  function checkbox(file) {
    const box = document.createElement("input");
    box.type = "checkbox";
    box.className = "document-select";
    box.setAttribute("aria-label", `选择 ${file.name}（${file.externalId || file.id}）`);
    box.onchange = () => {
      if (box.checked) selected.set(file.id, file); else selected.delete(file.id);
      update();
    };
    boxes.set(file.id, box);
    return box;
  }
  async function run(kind, files = [...selected.values()]) {
    if (busy || !files.length) return;
    busy = true;
    clearTimeout(ctx.state.searchTimer);
    const unlock = lockControls();
    const revision = ctx.state.generation;
    let refreshed = false;
    try {
      if (!await ctx.listing.confirm(`${labels[kind]} ${files.length} 份文稿`, description(ctx, kind, files), kind !== "restore")) return;
      if (revision !== ctx.state.generation) return;
      ctx.deps.notice();
      $("document-operation-result").hidden = false;
      $("document-operation-errors").replaceChildren();
      for (const id of ["retry", "undo", "view", "refresh"]) $(`document-operation-${id}`).hidden = true;
      const result = await runOperations(ctx.deps.api, kind, files, (done, total) => {
        $("document-operation-status").textContent = `${labels[kind]}中：${done} / ${total}`;
      });
      let refreshError = false;
      refreshed = true;
      try { await ctx.listing.load(true); } catch { refreshError = true; }
      const ids = new Set((ctx.state.items || []).map((file) => file.id));
      for (const { file } of [...result.failed, ...result.skipped]) if (ids.has(file.id)) selected.set(file.id, file);
      showResult(ctx, run, kind, result, refreshError);
    } finally {
      busy = false;
      unlock(refreshed);
      update();
    }
  }
  $("document-select-all").onchange = () => {
    selected.clear();
    if ($("document-select-all").checked) for (const file of ctx.state.items || []) selected.set(file.id, file);
    update();
  };
  $("document-selection-clear").onclick = () => { selected.clear(); update(); };
  for (const kind of Object.keys(labels)) $(`document-bulk-${kind}`).onclick = () => run(kind);
  return { update, clear, checkbox, run };
}
