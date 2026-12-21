import { $, json, textElement } from "./ui.js";

export function sendFile(api, {path, share}, file, name = file.name) {
  const body = new FormData();
  body.append("file", file, name);
  return api("/upload?" + new URLSearchParams({path, share}), {method: "POST", body});
}

async function collect(entry, entries, prefix = "") {
  const name = prefix + entry.name;
  if (entry.isFile) {
    entries.push({name, read: () => new Promise((ok, fail) => entry.file(ok, fail))});
    return;
  }
  const reader = entry.createReader();
  let empty = true;
  for (;;) {
    const chunk = await new Promise((ok, fail) => reader.readEntries(ok, fail));
    if (!chunk.length) break;
    empty = false;
    for (const child of chunk) await collect(child, entries, name + "/");
  }
  if (empty) entries.push({name});
}

function uploader(api, {share, path}) {
  const ready = new Set();
  return async ({name, read}) => {
    const parts = name.split("/");
    if (parts.some(part => !part || part.startsWith(".") || part.startsWith("~$") || part.includes("\\")))
      throw new Error("隐藏文件、临时文件或无效名称");
    if (read) parts.pop();
    let parent = path;
    for (const part of parts) {
      parent = parent ? parent + "/" + part : part;
      if (ready.has(parent)) continue;
      try { await api("/folder", json({share, path: parent})); }
      catch (error) { if (error.code !== "NAS_EXISTS") throw error; }
      ready.add(parent);
    }
    if (read) await sendFile(api, {share, path: parent}, await read());
  };
}

export function bindNasTransfer(api, directory, refresh) {
  const panel = $("nas-browser"), result = $("nas-transfer"), status = $("nas-progress");
  const failures = $("nas-failures"), close = $("nas-dismiss");
  close.onclick = () => { result.hidden = true; failures.replaceChildren(); };

  async function upload(files, roots = []) {
    if (panel.inert || !directory().manage || $("nas-create").inert) return;
    const send = uploader(api, directory());
    const entries = [];
    panel.inert = close.hidden = true;
    result.hidden = false;
    failures.replaceChildren();
    status.textContent = "正在读取文件…";
    $("document-browser").scrollTop = 0;
    try {
      if (roots.length && roots.every(Boolean)) {
        for (const root of roots) await collect(root, entries);
      } else {
        for (const file of files)
          entries.push({name: file.webkitRelativePath || file.name, read: () => file});
      }
      if (!entries.length) { status.textContent = "没有可上传的文件"; return; }
      let done = 0, skipped = 0, failed = 0;
      for (const [index, entry] of entries.entries()) {
        status.textContent = "正在上传 " + (index + 1) + " / " + entries.length + "　" + entry.name;
        try { await send(entry); done++; }
        catch (error) {
          const exists = error.code === "NAS_EXISTS";
          if (exists) skipped++; else failed++;
          failures.append(textElement("li", entry.name + "　" + (exists ? "同名，已跳过" : error.message)));
          if (error.code === "NAS_CHANGED") throw error;
        }
      }
      await refresh();
      status.textContent = "已上传 " + done + " 项" + (skipped ? "，同名跳过 " + skipped + " 项" : "") +
        (failed ? "，失败 " + failed + " 项" : "");
    } catch (error) {
      status.textContent = "上传中断，请刷新核对。" + error.message;
    } finally { panel.inert = close.hidden = false; }
  }

  for (const [button, input] of [["nas-upload", "nas-file"], ["nas-upload-folder", "nas-folder-files"]]) {
    const picker = $(input);
    $(button).onclick = () => picker.click();
    picker.onchange = () => { upload([...picker.files]); picker.value = ""; };
  }
  panel.ondragover = event => {
    event.preventDefault();
    if (directory().manage && event.dataTransfer.types.includes("Files")) panel.classList.add("dropping");
  };
  panel.ondragleave = event => {
    if (!panel.contains(event.relatedTarget)) panel.classList.remove("dropping");
  };
  panel.ondrop = event => {
    event.preventDefault();
    panel.classList.remove("dropping");
    const {items, files} = event.dataTransfer;
    if (files.length) upload([...files], [...items].filter(item => item.kind === "file").map(item => item.webkitGetAsEntry?.()));
  };
}
