import { bindNasTransfer, sendFile } from "./nas-transfer.js";
import { $, json, downloadBlob, readJson, textElement } from "./ui.js";
import { fileMenu } from "./document-browser/actions.js";

function action(label, run, danger = false) {
  const button = textElement("button", label, danger ? "text-button danger" : "text-button");
  button.type = "button";
  button.onclick = async () => {
    button.disabled = true;
    try { await run(); }
    catch (error) { $("nas-message").textContent = error.message; }
    finally { button.disabled = false; }
  };
  return button;
}

async function download(ctx, directory, names) {
  const base = ctx.state.nasOnly ? "/nas" : "/admin/nas";
  const {path, share} = directory;
  const single = names.length === 1;
  if (names.length > 100) throw new Error("每次最多打包 100 份文档。");
  const body = single ? {path: join(path, names[0]), share} : {path, share, names};
  const response = await fetch("/api/v1" + base + (single ? "/download" : "/archive"), {
    ...json(body),
    headers: {
      "Content-Type": "application/json",
      Authorization: "Bearer " + ctx.state.workspaceAuth,
    },
  });
  if (!response.ok) {
    const data = await readJson(response);
    throw new Error(ctx.state.errors[data.error] || "下载失败，请刷新重试。");
  }
  downloadBlob(await response.blob(), single ? names[0] : "NAS.zip");
}

function join(path, name) {
  return path ? path + "/" + name : name;
}

async function perform(tasks, label, refresh) {
  const panel = $("nas-browser"), message = $("nas-message");
  panel.inert = true;
  const failures = [];
  try {
    for (const [index, task] of tasks.entries()) {
      message.textContent = label + (tasks.length > 1 ? " " + (index + 1) + " / " + tasks.length : "…");
      try { await task.run(); }
      catch (error) { failures.push(task.name + "　" + error.message); }
    }
    if (refresh) await refresh();
    if (failures.length > 0) {
      const count = failures.length > 1 ? "共 " + failures.length + " 项未完成。 " : "";
      message.textContent = count + failures.join("\n");
    } else if (!refresh) message.textContent = "";
  } finally { panel.inert = false; }
}

export function bindNasActions(ctx, api, directory, refresh) {
  bindNasTransfer(api, directory, refresh);
  document.addEventListener("click", event => {
    for (const menu of document.querySelectorAll("#nas-create details[open]"))
      if (!menu.contains(event.target) || event.target.closest("button")) menu.open = false;
  });
  document.addEventListener("keydown", event => {
    const menu = $("nas-create").querySelector("details[open]");
    if (event.key === "Escape" && menu) {
      menu.open = false;
      menu.querySelector("summary").focus();
    }
  });

  function rename(name, blank = "") {
    const {path, share} = directory();
    ctx.documents.rename({
      name: name || (blank ? "新建文档." + blank : "新建文件夹"), newFolder: !name && !blank, newDocument: !!blank,
      renameOnNas: async (next) => {
        if (name && next === name) return;
        if (!next || /[\\/]/.test(next)) throw new Error("请输入有效名称。");
        if (blank) {
          if (!next.toLowerCase().endsWith("." + blank)) next += "." + blank;
          const response = await fetch("/static/blank/empty." + blank);
          if (!response.ok) throw new Error("未能读取空白模板。");
          await sendFile(api, {path, share}, await response.blob(), next);
        } else if (name) await api("/rename", json({path: join(path, name), share, name: next}));
        else await api("/folder", json({path: join(path, next), share}));
        await refresh();
      },
    });
  }
  $("nas-folder-new").onclick = () => rename("");

  for (const button of $("nas-create").querySelectorAll("[data-blank]"))
    button.onclick = () => rename("", button.dataset.blank);

  async function remove(names) {
    const {path, share} = directory();
    const what = names.length === 1 ? "「" + names[0] + "」" : "选中的 " + names.length + " 份文档";
    if (!await ctx.documents.confirm("删除", "将从 NAS 删除" + what + "，所有人将无法再访问。", true)) return;
    const tasks = names.map(name => ({name, run: () => api("/delete", json({path: join(path, name), share}))}));
    return perform(tasks, "正在删除", refresh);
  }

  const save = names => perform([{name: "下载", run: () => download(ctx, directory(), names)}], "正在下载");
  function row(name, preview) {
    const group = textElement("div", "", "document-actions");
    if (preview) group.append(action("预览", preview));
    else group.append(textElement("span", "不可编辑", "nas-read-only"));
    group.append(action("下载", () => save([name])));
    if (preview && directory().manage) group.append(fileMenu(name,
      action("重命名", () => rename(name)),
      action("删除", () => remove([name]), true),
    ));
    return group;
  }
  return { row, save, remove };
}
