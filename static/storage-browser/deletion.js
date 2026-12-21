import { $ } from "./common.js";

function confirmDelete(ctx, items) {
  if (!ctx.state.config || !items.length) return;
  if (items.some((item) => item.protected)) {
    ctx.navigation.error(new Error("系统文稿目录受保护，请在文稿列表或历史版本中删除。"));
    return;
  }
  ctx.state.deleteItems = items;
  ctx.state.deleteConfig = { ...ctx.state.config };
  $("storage-delete-name").textContent = items
    .map((item) => item.displayName || item.name)
    .join("\n");
  $("storage-delete-title").textContent =
    items.length === 1 ? "删除文件" : `删除 ${items.length} 个文件`;
  const linked = items.reduce(
    (sum, item) => sum + (item.linkedDocuments || 0),
    0,
  );
  $("storage-delete-linked").textContent = linked
    ? `关联文稿 ${linked} 份`
    : "";
  $("storage-delete-linked").hidden = !linked;
  $("storage-delete-error").hidden = true;
  $("storage-delete-dialog").showModal();
}

export function createController(ctx) {
  return { confirmDelete: confirmDelete.bind(null, ctx) };
}
