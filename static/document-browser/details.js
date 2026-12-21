import { $, formatBytes, formatDateTime, textElement } from "../ui.js";

export function expiry(ctx, file) {
  const days = ctx.state.trashRetentionDays;
  return Number.isFinite(days)
    ? `预计清理：${formatDateTime((file.deletedAt + days * 86400) * 1000)}`
    : "清理时间以回收站保留设置为准";
}

export function showDetails(ctx, file) {
  $("document-detail-title").textContent = file.name;
  const rows = [
    ["调用方", `${file.clientName || file.clientId} (${file.clientId})`],
    ["来源", file.source === "external" ? "外部业务文稿" : "本地托管文稿"],
    ["文稿 ID", file.id],
    ["业务文件 ID", file.externalId || "—"],
    ["内容版本", file.version || "—"],
    ["大小", formatBytes(file.size)],
    ["最近保存", formatDateTime(file.savedAt * 1000)],
  ];
  if (file.deletedAt) rows.push(["删除时间", formatDateTime(file.deletedAt * 1000)], ["回收站", expiry(ctx, file)]);
  $("document-detail-body").replaceChildren(...rows.map(([key, value]) => textElement("p", `${key}：${value}`)));
  $("document-detail-dialog").showModal();
}
