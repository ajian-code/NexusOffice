import { textElement } from "../ui.js";
import { formatBytes, formatDateTime } from "../ui.js";
import { $ } from "./common.js";

async function status(ctx) {
  if (ctx.state.statusBusy) return;
  ctx.state.statusBusy = true;
  $("status-refresh").disabled = true;
  try {
    const [data, callers] = await Promise.all([
      ctx.deps.api("/admin/status"),
      ctx.deps.api("/admin/usage"),
    ]);
    if (!$("status-panel").hidden) ctx.deps.notice();
    $("service-health").replaceChildren(
      textElement(
        "span",
        `编辑器 · ${data.editor.status === "ok" ? "正常" : "不可用"}`,
        data.editor.status === "ok" ? "status-ok" : "status-failed",
      ),
      textElement(
        "span",
        `存储连接 · ${data.storage.status === "ok" ? "正常" : "不可用"}`,
        data.storage.status === "ok" ? "status-ok" : "status-failed",
      ),
    );
    if (data.nas) {
      const ok = data.nas.status === "ok";
      $("service-health").append(textElement("span", `NAS · ${ok ? "正常" : "不可用"}`, ok ? "status-ok" : "status-failed"));
    }
    capacity(data);
    $("status-metrics").replaceChildren();
    for (const [label, value] of [
      ["工作台文稿", data.files],
      ["回收站", data.trashed],
      ["历史版本", data.historyVersions],
      ["存储对象", data.storedObjects],
      ["托管内容", formatBytes(data.storageBytes)],
      ["占用及预留连接", data.reservedSessions + " / " + data.capacity.sessions],
      ["同时在线文稿上限", data.capacity.documents],
      ["单文稿连接上限", data.capacity.perDocument],
    ]) {
      const pair = document.createElement("div");
      pair.append(textElement("dt", label), textElement("dd", value));
      $("status-metrics").append(pair);
    }
    $("caller-usage").replaceChildren();
    const header = textElement("div", "", "usage-row usage-header");
    ["来源应用", "文稿", "托管空间", "活跃会话"].forEach((label) =>
      header.append(textElement("span", label)),
    );
    $("caller-usage").append(header);
    for (const caller of callers) {
      const row = textElement("div", "", "usage-row");
      row.append(
        textElement("strong", caller.name),
        textElement("span", caller.files),
        textElement("span", formatBytes(caller.storageBytes)),
        textElement("span", caller.sessions),
      );
      row.title = caller.clientId;
      $("caller-usage").append(row);
    }
    $("status-checked").textContent = formatDateTime(data.checkedAt * 1000);
  } catch (error) {
    ctx.deps.notice(error.message, true);
  } finally {
    ctx.state.statusBusy = false;
    $("status-refresh").disabled = false;
  }
}

function capacity(data) {
  const list = $("capacity-metrics");
  list.replaceChildren();
  for (const [label, value] of [
    ["在线会话", data.activeSessions],
    ["在线文稿", data.activeDocuments],
    ["保存异常", data.saveErrors],
    ["本地可用空间", formatBytes(data.diskFreeBytes)],
  ]) {
    const item = document.createElement("div");
    const count = textElement("dd", value);
    if (label === "保存异常" && value) count.className = "save-alert";
    item.append(textElement("dt", label), count);
    list.append(item);
  }
}

export function createController(ctx) {
  return { status: status.bind(null, ctx) };
}
