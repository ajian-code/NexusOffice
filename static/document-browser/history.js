import { downloadBlob } from "../ui.js";
import { formatBytes, formatDateTime } from "../ui.js";
import { $, json } from "../ui.js";

function rename(ctx, file) {
  ctx.state.renaming = file;
  $("rename-title").textContent = file.newFolder ? "新建文件夹" : file.newDocument ? "新建文档" : "重命名";
  $("rename-input").labels[0].textContent = file.newFolder ? "文件夹名称" : "文件名称";
  $("rename-submit").textContent = file.newFolder || file.newDocument ? "创建" : "保存";
  $("rename-input").value = file.name;
  $("rename-error").hidden = true;
  $("rename-dialog").showModal();
  $("rename-input").focus();
  $("rename-input").setSelectionRange(0, file.newFolder ? file.name.length : file.name.length - 5);
}

async function showHistory(ctx, file) {
  ctx.state.historyFile = { ...file };
  $("history-controls").disabled = false;
  $("history-selection").hidden = true;
  $("history-filename").textContent = file.name;
  $("history-error").hidden = true;
  $("history-list").replaceChildren();
  $("history-dialog").showModal();
  try {
    await loadHistory(ctx);
  } catch (error) {
    historyError(ctx, error);
  }
}

function historyError(ctx, error) {
  if ($("history-dialog").open) {
    $("history-error").textContent = error.message;
    $("history-error").hidden = false;
  } else ctx.deps.notice(error.message);
}

async function downloadVersion(ctx, file, version) {
  try {
    const response = await fetch(
      `/api/v1/files/${file.id}/versions/${version.id}/download`,
      { headers: { Authorization: `Bearer ${ctx.deps.token()}` } },
    );
    if (!response.ok) throw new Error("下载失败，请刷新后重试。");
    downloadBlob(await response.blob(), file.name);
  } catch (error) {
    historyError(ctx, error);
  }
}

async function loadHistory(ctx) {
  const file = ctx.state.historyFile;
  const versions = await ctx.deps.api(`/files/${file.id}/versions`);
  if (file !== ctx.state.historyFile || !$("history-dialog").open) return;
  $("history-list").replaceChildren();
  const selection = historySelection(ctx, file);
  for (const version of versions) {
    const row = document.createElement("div");
    row.className = "version-row";
    const info = document.createElement("div");
    const title = document.createElement("strong");
    title.textContent = `${version.savedAt ? formatDateTime(version.savedAt * 1000) : "时间未记录"}${version.current ? " · 当前内容" : ""}`;
    const meta = document.createElement("small");
    meta.textContent = `${{ original: "上传原件", save: "编辑保存", restore: "版本恢复" }[version.source]} · 保存记录用户：${version.displayName || file.clientName || file.clientId} · ${formatBytes(version.size)}`;
    if (version.canDelete) {
      const checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.onchange = selection.update;
      const label = document.createElement("label");
      label.className = "version-select";
      label.append(checkbox, title);
      info.append(label, meta);
      selection.entries.push({ version, row, checkbox });
    } else info.append(title, meta);
    const actions = document.createElement("div");
    actions.className = "document-actions";
    actions.append(
      ctx.listing.action("下载", () =>
        downloadVersion(ctx, file, version),
      ),
    );
    if (!version.current)
      actions.append(
        ctx.listing.action("恢复", async () => {
          if (
            !(await ctx.listing.confirm(
              "恢复版本",
              "恢复会生成历史记录并按保留数量清理，已有授权将撤销。",
            ))
          )
            return;
          try {
            await ctx.deps.restoreVersion(file, version);
            $("history-dialog").close();
            await ctx.listing.load();
            ctx.deps.notice("已恢复版本。");
          } catch (error) {
            historyError(ctx, error);
          }
        }),
      );
    if (version.canDelete)
      actions.append(ctx.listing.action("删除", () => deleteVersions(ctx, file,
        selection.entries.filter((entry) => entry.version.id === version.id), selection), true));
    row.append(info, actions);
    $("history-list").append(row);
  }
  selection.update();
}

function historySelection(ctx, file) {
  const selection = { entries: [] };
  const all = $("history-select-all");
  const button = $("history-delete-selected");
  selection.update = () => {
    const count = selection.entries.filter((entry) => entry.checkbox.checked).length;
    $("history-selection").hidden = selection.entries.length === 0;
    all.checked = count > 0 && count === selection.entries.length;
    all.indeterminate = count > 0 && count < selection.entries.length;
    button.disabled = count === 0;
    button.textContent = `删除所选（${count}）`;
  };
  all.onchange = () => {
    for (const entry of selection.entries) entry.checkbox.checked = all.checked;
    selection.update();
  };
  button.onclick = () => deleteVersions(ctx, file,
    selection.entries.filter((entry) => entry.checkbox.checked), selection, true);
  return selection;
}

async function deleteVersions(ctx, file, entries, selection, batch = false) {
  const controls = $("history-controls");
  if (!entries.length || controls.disabled) return;
  controls.disabled = true;
  try {
    if (!(await ctx.listing.confirm(
      "删除历史版本",
      `将永久删除「${file.name}」的 ${entries.length} 条历史记录，无法撤销。当前文稿不变；内容仍被其他版本引用时不会释放空间。`,
      true,
    ))) return;
    if (file !== ctx.state.historyFile || !$("history-dialog").open) return;
    $("history-error").hidden = true;
    const path = `/files/${file.id}/versions/`;
    await ctx.deps.api(batch ? path + "delete" : path + entries[0].version.id,
      batch ? json({ versionIds: entries.map((entry) => entry.version.id) }) : { method: "DELETE" });
    if (file !== ctx.state.historyFile || !$("history-dialog").open) return;
    for (const entry of entries) entry.row.remove();
    selection.entries = selection.entries.filter((entry) => !entries.includes(entry));
    selection.update();
    try {
      await loadHistory(ctx);
    } catch {
      if (file === ctx.state.historyFile)
        historyError(ctx, new Error("历史版本已删除，列表刷新失败，请重新打开历史版本。"));
    }
  } catch (error) {
    if (file === ctx.state.historyFile) historyError(ctx, error);
  } finally {
    if (file === ctx.state.historyFile) controls.disabled = false;
  }
}

export function createController(ctx) {
  return {
    rename: rename.bind(null, ctx),
    showHistory: showHistory.bind(null, ctx),
  };
}
