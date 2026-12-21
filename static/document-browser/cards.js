import { documentSymbol, formatBytes, formatDateTime, textElement } from "../ui.js";
import { expiry, showDetails } from "./details.js";
import { renderActions } from "./actions.js";

export function renderCard(ctx, file) {
  const card = document.createElement("article");
  card.className = "document-card";
  const name = document.createElement("button");
  name.className = "document-open";
  const symbol = document.createElement("span");
  symbol.className = "document-symbol";
  symbol.setAttribute("aria-hidden", "true");
  documentSymbol(symbol, file.name);
  const title = document.createElement("span");
  title.className = "document-card-title";
  title.textContent = file.name;
  name.append(symbol, title);
  name.title = file.name;

  name.onclick = () => {
    if (ctx.state.deleted) return showDetails(ctx, file);
    ctx.state.generation++;
    const mode = file.source !== "external" && file.canEdit ? "edit" : "view";
    ctx.deps.onOpen(file, mode).catch((error) => ctx.deps.notice(error.message));
  };
  const details = document.createElement("div");
  details.className = "document-details";
  const identity = document.createElement("span");
  identity.className = "document-client";
  identity.textContent = ctx.state.groups.find((group) => group.id === file.clientId)?.local
    ? "本地文稿" : file.clientName || file.clientId;
  if (file.nas) identity.textContent = "NAS";
  identity.title = file.nas?.path || identity.textContent;
  const size = document.createElement("span");
  size.className = "document-size";
  size.textContent = `${formatBytes(file.size)}${file.source === "external" ? " · 外部文稿" : ""}`;
  const date = document.createElement("time");
  date.textContent = `${ctx.state.deleted ? "删除于" : "保存于"} ${formatDateTime(
    (ctx.state.deleted ? file.deletedAt : file.savedAt) * 1000,
  )}`;
  details.append(identity);
  details.append(size);
  const main = document.createElement("div");
  main.className = "document-info";
  main.append(name, details, date);
  const identifier = textElement("small", `编号：${file.externalId || file.id}`, "document-identifier");
  identifier.title = identifier.textContent;
  main.append(identifier);
  if (ctx.state.deleted) main.append(textElement("small", expiry(ctx, file), "document-identifier"));
  card.append(main, renderActions(ctx, file));
  if (ctx.deps.section !== "home") card.append(ctx.bulk.checkbox(file));
  return card;
}
